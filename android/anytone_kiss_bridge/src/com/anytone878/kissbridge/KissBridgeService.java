package com.anytone878.kissbridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;
import android.bluetooth.BluetoothGattService;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.BluetoothStatusCodes;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Date;
import java.util.Deque;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Foreground service bridging AnyTone D878UV/UVII BLE UART (0xFFE1: 0xFFE2 Notify / 0xFFE3 Write)
 * to a local TCP KISS server (127.0.0.1:8001) for APRSdroid, WoAD (Winlink / Packet BBS), etc.
 */
public class KissBridgeService extends Service {
    public static final String ACTION_START = "com.anytone878.kissbridge.START";
    public static final String ACTION_STOP  = "com.anytone878.kissbridge.STOP";
    public static final String EXTRA_MAC    = "mac";
    public static final String EXTRA_NAME   = "name";
    public static final String EXTRA_PORT   = "port";

    public static final UUID SVC_UUID       = UUID.fromString("0000ffe1-0000-1000-8000-00805f9b34fb");
    public static final UUID TX_NOTIFY_UUID = UUID.fromString("0000ffe2-0000-1000-8000-00805f9b34fb");
    public static final UUID RX_WRITE_UUID  = UUID.fromString("0000ffe3-0000-1000-8000-00805f9b34fb");
    public static final UUID CCCD_UUID      = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb");

    private static final String CHANNEL_ID = "anytone_kiss_bridge";
    private static final int NOTIF_ID = 1001;
    private static final int BLE_CHUNK = 8;
    private static final int BLE_PACE_MS = 35;
    private static final int FRAME_GAP_MS = 2500;
    private static final int MAX_LOG_LINES = 1000;

    public interface Listener {
        void onStateChanged();
        void onLogLine(String line);
    }

    private static final Object LOCK = new Object();
    private static volatile KissBridgeService instance;
    private static final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<>();
    private static final Deque<String> logHistory = new ArrayDeque<>(MAX_LOG_LINES);

    private static volatile String bleState = "Stopped";
    private static volatile String radioName = "";
    private static volatile String radioMac = "";
    private static volatile int tcpPort = 8001;
    private static volatile boolean tcpListening = false;
    private static final AtomicInteger rxFrames = new AtomicInteger(0);
    private static final AtomicInteger txFrames = new AtomicInteger(0);
    private static final AtomicInteger rxBytes = new AtomicInteger(0);
    private static final AtomicInteger txBytes = new AtomicInteger(0);

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private volatile boolean running = false;

    private PowerManager.WakeLock wakeLock;
    private BluetoothGatt gatt;
    private volatile BluetoothGattCharacteristic rxWriteChar;
    private volatile boolean bleReady = false;

    private ServerSocket serverSocket;
    private Thread tcpAcceptThread;
    private Thread bleWriterThread;
    private final CopyOnWriteArrayList<Socket> tcpClients = new CopyOnWriteArrayList<>();
    private final LinkedBlockingQueue<TxItem> bleTxQueue = new LinkedBlockingQueue<>(512);
    private final KissCodec.Decoder rxDecoder = new KissCodec.Decoder();
    private volatile java.util.concurrent.CountDownLatch writeAckLatch;
    private volatile int lastWriteStatus = -1;

    private static final class TxItem {
        final byte[] data;
        final boolean isDataFrame;
        final String okLog;
        TxItem(byte[] data, boolean isDataFrame, String okLog) {
            this.data = data;
            this.isDataFrame = isDataFrame;
            this.okLog = okLog;
        }
    }

    private final Runnable reconnectRunnable = new Runnable() {
        @Override
        public void run() {
            if (running && radioMac != null && !radioMac.isEmpty()) {
                connectBle(radioMac);
            }
        }
    };

    public static KissBridgeService getInstance() { return instance; }
    public static boolean isRunning() { return instance != null && instance.running; }
    public static boolean isBleReady() { return instance != null && instance.bleReady; }
    public static String getBleState() { return bleState; }
    public static String getRadioName() { return radioName; }
    public static String getRadioMac() { return radioMac; }
    public static int getTcpPort() { return tcpPort; }
    public static boolean isTcpListening() { return tcpListening; }
    public static int getClientCount() { return instance != null ? instance.tcpClients.size() : 0; }
    public static int getRxFrames() { return rxFrames.get(); }
    public static int getTxFrames() { return txFrames.get(); }
    public static int getRxBytes() { return rxBytes.get(); }
    public static int getTxBytes() { return txBytes.get(); }

    public static void addListener(Listener l) {
        listeners.addIfAbsent(l);
    }

    public static void removeListener(Listener l) {
        listeners.remove(l);
    }

    public static List<String> getLogSnapshot() {
        synchronized (LOCK) {
            return new ArrayList<>(logHistory);
        }
    }

    public static void clearLog() {
        synchronized (LOCK) {
            logHistory.clear();
        }
        notifyStateStatic();
    }

    private static void log(String msg) {
        String ts = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        String line = ts + " " + msg;
        synchronized (LOCK) {
            if (logHistory.size() >= MAX_LOG_LINES) {
                logHistory.removeFirst();
            }
            logHistory.addLast(line);
        }
        for (Listener l : listeners) {
            l.onLogLine(line);
        }
    }

    private static void notifyStateStatic() {
        for (Listener l : listeners) {
            l.onStateChanged();
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        createNotifChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null) return START_NOT_STICKY;
        String action = intent.getAction();
        if (ACTION_STOP.equals(action)) {
            shutdown();
            return START_NOT_STICKY;
        }
        if (ACTION_START.equals(action)) {
            String mac = intent.getStringExtra(EXTRA_MAC);
            String name = intent.getStringExtra(EXTRA_NAME);
            int port = intent.getIntExtra(EXTRA_PORT, 8001);
            if (mac == null || mac.isEmpty()) {
                log("ERR: No radio MAC address specified");
                stopSelf();
                return START_NOT_STICKY;
            }
            startBridge(mac, name != null ? name : mac, port);
        }
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        cleanup();
        instance = null;
        super.onDestroy();
    }

    private void startBridge(String mac, String name, int port) {
        if (running) {
            cleanup();
        }
        running = true;
        radioMac = mac;
        radioName = name;
        tcpPort = port;
        bleState = "Connecting...";
        bleReady = false;

        Notification notif = buildNotification();
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE);
        } else {
            startForeground(NOTIF_ID, notif);
        }

        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AnyToneKiss::Bridge");
                wakeLock.acquire();
            }
        } catch (Throwable ignored) {}

        startTcpServer(port);
        startBleWriter();
        connectBle(mac);
        updateState();
    }

    private void shutdown() {
        log("Bridge stopped");
        cleanup();
        bleState = "Stopped";
        tcpListening = false;
        notifyStateStatic();
        if (Build.VERSION.SDK_INT >= 24) {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } else {
            stopForeground(true);
        }
        stopSelf();
    }

    private void cleanup() {
        running = false;
        bleReady = false;
        rxWriteChar = null;
        mainHandler.removeCallbacks(reconnectRunnable);
        closeGatt();
        if (bleWriterThread != null) {
            bleWriterThread.interrupt();
            bleWriterThread = null;
        }
        bleTxQueue.clear();
        tcpListening = false;
        if (serverSocket != null) {
            try { serverSocket.close(); } catch (IOException ignored) {}
            serverSocket = null;
        }
        for (Socket s : tcpClients) {
            try { s.close(); } catch (IOException ignored) {}
        }
        tcpClients.clear();
        if (wakeLock != null && wakeLock.isHeld()) {
            try { wakeLock.release(); } catch (Throwable ignored) {}
        }
        wakeLock = null;
    }

    private void closeGatt() {
        BluetoothGatt g = gatt;
        gatt = null;
        rxWriteChar = null;
        bleReady = false;
        if (g != null) {
            try { g.disconnect(); } catch (Throwable ignored) {}
            try { g.close(); } catch (Throwable ignored) {}
        }
    }

    private void connectBle(String mac) {
        closeGatt();
        BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = bm != null ? bm.getAdapter() : null;
        if (adapter == null || !adapter.isEnabled()) {
            bleState = "Bluetooth OFF";
            log("ERR: Phone Bluetooth is OFF");
            updateState();
            return;
        }
        try {
            BluetoothDevice dev = adapter.getRemoteDevice(mac);
            bleState = "Connecting to " + radioName + "...";
            log("BLE connecting -> " + radioName + " (" + mac + ")");
            updateState();
            gatt = dev.connectGatt(this, false, gattCallback, BluetoothDevice.TRANSPORT_LE);
        } catch (SecurityException se) {
            bleState = "Permission denied";
            log("ERR: Missing Bluetooth permission: " + se.getMessage());
            updateState();
        } catch (Throwable t) {
            bleState = "BLE error";
            log("ERR: connectGatt failed: " + t.getMessage());
            updateState();
        }
    }

    private final BluetoothGattCallback gattCallback = new BluetoothGattCallback() {
        @Override
        public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            if (g != gatt) return;
            if (newState == BluetoothProfile.STATE_CONNECTED && status == BluetoothGatt.GATT_SUCCESS) {
                bleState = "Discovering services...";
                log("BLE connected; discovering GATT services...");
                updateState();
                try {
                    g.discoverServices();
                } catch (SecurityException se) {
                    log("ERR: discoverServices permission: " + se.getMessage());
                }
            } else {
                bleReady = false;
                rxWriteChar = null;
                log("BLE disconnected (status=" + status + ")");
                closeGatt();
                if (running) {
                    bleState = "Reconnecting...";
                    updateState();
                    mainHandler.removeCallbacks(reconnectRunnable);
                    mainHandler.postDelayed(reconnectRunnable, 2500);
                } else {
                    bleState = "Disconnected";
                    updateState();
                }
            }
        }

        @Override
        public void onServicesDiscovered(BluetoothGatt g, int status) {
            if (g != gatt) return;
            if (status != BluetoothGatt.GATT_SUCCESS) {
                log("ERR: GATT discovery failed status=" + status);
                return;
            }
            BluetoothGattService svc = g.getService(SVC_UUID);
            if (svc == null) {
                bleState = "No 0xFFE1 service";
                log("ERR: Service 0xFFE1 not found on this device!");
                updateState();
                return;
            }
            BluetoothGattCharacteristic txNotify = svc.getCharacteristic(TX_NOTIFY_UUID);
            BluetoothGattCharacteristic rxWrite = svc.getCharacteristic(RX_WRITE_UUID);
            if (txNotify == null || rxWrite == null) {
                bleState = "Missing 0xFFE2/FFE3";
                log("ERR: Characteristics 0xFFE2/0xFFE3 missing");
                updateState();
                return;
            }
            rxWriteChar = rxWrite;
            try {
                g.setCharacteristicNotification(txNotify, true);
                BluetoothGattDescriptor cccd = txNotify.getDescriptor(CCCD_UUID);
                if (cccd != null) {
                    if (Build.VERSION.SDK_INT >= 33) {
                        g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                    } else {
                        cccd.setValue(BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE);
                        g.writeDescriptor(cccd);
                    }
                    log("Enabling 0xFFE2 notifications...");
                } else {
                    bleReady = true;
                    bleState = "Connected (" + radioName + ")";
                    log("READY (no CCCD): BLE <-> TCP 127.0.0.1:" + tcpPort);
                    updateState();
                }
            } catch (SecurityException se) {
                log("ERR: enable notify permission: " + se.getMessage());
            }
        }

        @Override
        public void onDescriptorWrite(BluetoothGatt g, BluetoothGattDescriptor descriptor, int status) {
            if (g != gatt) return;
            if (CCCD_UUID.equals(descriptor.getUuid())) {
                if (status == BluetoothGatt.GATT_SUCCESS) {
                    bleReady = true;
                    bleState = "Connected (" + radioName + ")";
                    log("READY: BLE 0xFFE1 active <-> TCP 127.0.0.1:" + tcpPort);
                    // Silent KISS TXDELAY handshake (no RF TX) flips radio's TNC badge to solid blue
                    enqueueBleTx(KissCodec.encode(0x01, new byte[]{(byte) 35}), false, null);
                    updateState();
                } else {
                    log("ERR: CCCD write failed status=" + status);
                }
            }
        }

        @Override
        public void onCharacteristicWrite(BluetoothGatt g, BluetoothGattCharacteristic ch, int status) {
            if (g != gatt) return;
            lastWriteStatus = status;
            java.util.concurrent.CountDownLatch latch = writeAckLatch;
            if (latch != null) latch.countDown();
        }

        // Android 13+ (API 33+)
        @Override
        public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch, byte[] value) {
            if (g != gatt) return;
            if (TX_NOTIFY_UUID.equals(ch.getUuid()) && value != null && value.length > 0) {
                handleBleRx(value);
            }
        }

        // Android 8..12 (API 26..32)
        @SuppressWarnings("deprecation")
        @Override
        public void onCharacteristicChanged(BluetoothGatt g, BluetoothGattCharacteristic ch) {
            if (Build.VERSION.SDK_INT < 33 && g == gatt && TX_NOTIFY_UUID.equals(ch.getUuid())) {
                byte[] value = ch.getValue();
                if (value != null && value.length > 0) {
                    handleBleRx(value);
                }
            }
        }
    };

    private void handleBleRx(byte[] chunk) {
        rxBytes.addAndGet(chunk.length);
        // Forward raw KISS bytes to all connected TCP clients immediately
        for (Socket s : tcpClients) {
            try {
                OutputStream os = s.getOutputStream();
                synchronized (s) {
                    os.write(chunk);
                    os.flush();
                }
            } catch (IOException e) {
                try { s.close(); } catch (IOException ignored) {}
                tcpClients.remove(s);
            }
        }
        // Decode KISS frames for live UI packet monitor
        List<byte[]> frames = rxDecoder.feed(chunk, 0, chunk.length);
        for (byte[] f : frames) {
            if (f.length >= 2 && (f[0] & 0x0F) == 0) {
                rxFrames.incrementAndGet();
                log("RX: " + KissCodec.decodeAx25Tnc2(f, 1, f.length - 1));
                updateState();
            }
        }
    }

    private void startBleWriter() {
        bleWriterThread = new Thread(() -> {
            while (running && !Thread.currentThread().isInterrupted()) {
                try {
                    TxItem item = bleTxQueue.poll(500, TimeUnit.MILLISECONDS);
                    if (item == null) continue;
                    boolean ok = writeBlePaced(item.data);
                    if (ok && item.okLog != null) {
                        log(item.okLog);
                    }
                    if (ok && item.isDataFrame && running) {
                        // Wait for radio's 1200-baud AFSK TX to finish before sending next frame
                        Thread.sleep(FRAME_GAP_MS);
                    }
                } catch (InterruptedException ie) {
                    break;
                }
            }
        }, "BleKissWriter");
        bleWriterThread.start();
    }

    private boolean writeBlePaced(byte[] data) {
        BluetoothGatt g = gatt;
        BluetoothGattCharacteristic ch = rxWriteChar;
        if (g == null || ch == null || !bleReady) {
            log("WARN: Dropping " + data.length + "B TX (BLE not ready)");
            return false;
        }
        // Prefer ACKed WRITE_TYPE_DEFAULT so no chunk is silently dropped near RF TX
        boolean useAck = (ch.getProperties() & BluetoothGattCharacteristic.PROPERTY_WRITE) != 0;
        int writeType = useAck
                ? BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                : BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE;
        for (int off = 0; off < data.length && running; off += BLE_CHUNK) {
            int n = Math.min(BLE_CHUNK, data.length - off);
            byte[] chunk = Arrays.copyOfRange(data, off, off + n);
            boolean sent = false;
            for (int attempt = 0; attempt < 5 && running; attempt++) {
                java.util.concurrent.CountDownLatch latch = useAck
                        ? new java.util.concurrent.CountDownLatch(1) : null;
                writeAckLatch = latch;
                lastWriteStatus = -1;
                boolean started = false;
                try {
                    if (Build.VERSION.SDK_INT >= 33) {
                        int rc = g.writeCharacteristic(ch, chunk, writeType);
                        started = (rc == BluetoothStatusCodes.SUCCESS);
                    } else {
                        ch.setWriteType(writeType);
                        ch.setValue(chunk);
                        started = g.writeCharacteristic(ch);
                    }
                } catch (SecurityException se) {
                    log("ERR: BLE write permission: " + se.getMessage());
                    return false;
                } catch (Throwable t) {
                    log("ERR: BLE write: " + t.getMessage());
                    return false;
                }
                if (started) {
                    if (!useAck) {
                        sent = true;
                        break;
                    }
                    try {
                        if (latch.await(600, TimeUnit.MILLISECONDS) && lastWriteStatus == BluetoothGatt.GATT_SUCCESS) {
                            sent = true;
                            break;
                        }
                    } catch (InterruptedException e) {
                        return false;
                    }
                }
                try { Thread.sleep(40); } catch (InterruptedException e) { return false; }
            }
            writeAckLatch = null;
            if (!sent) {
                log("ERR: BLE chunk ACK failed at off=" + off + "/" + data.length + " (st=" + lastWriteStatus + ")");
                return false;
            }
            txBytes.addAndGet(n);
            try { Thread.sleep(BLE_PACE_MS); } catch (InterruptedException e) { return false; }
        }
        updateState();
        return true;
    }

    public void enqueueBleTx(byte[] data, boolean isDataFrame, String okLog) {
        if (!running) return;
        if (!bleTxQueue.offer(new TxItem(data, isDataFrame, okLog))) {
            log("WARN: BLE TX queue full");
        }
    }

    public void sendTxDelayTest(int val) {
        byte[] pkt = KissCodec.encode(0x01, new byte[]{(byte) (val & 0xFF)});
        log("TEST: Sending KISS TXDELAY=" + (val * 10) + "ms...");
        enqueueBleTx(pkt, false, "TEST OK: Radio BLE ACKed TXDELAY (link good!)");
    }

    public void sendKissExit() {
        byte[] pkt = KissCodec.encode(0x06, "EXIT".getBytes(StandardCharsets.US_ASCII));
        log("CMD: Sending KISS EXIT to radio...");
        enqueueBleTx(pkt, false, "CMD OK: Radio ACKed KISS EXIT (TNC -> Off)");
    }

    private void startTcpServer(int port) {
        tcpAcceptThread = new Thread(() -> {
            try {
                ServerSocket ss = new ServerSocket();
                ss.setReuseAddress(true);
                ss.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), port));
                serverSocket = ss;
                tcpListening = true;
                log("TCP KISS listening on 127.0.0.1:" + port);
                updateState();
                while (running && !ss.isClosed()) {
                    Socket client = ss.accept();
                    client.setTcpNoDelay(true);
                    tcpClients.add(client);
                    log("TCP client connected (" + tcpClients.size() + " active)");
                    updateState();
                    spawnTcpReader(client);
                }
            } catch (IOException e) {
                if (running) {
                    tcpListening = false;
                    log("ERR: TCP server: " + e.getMessage());
                    updateState();
                }
            }
        }, "TcpKissAccept");
        tcpAcceptThread.start();
    }

    private void spawnTcpReader(Socket client) {
        new Thread(() -> {
            KissCodec.Decoder txDec = new KissCodec.Decoder();
            byte[] buf = new byte[1024];
            try {
                InputStream is = client.getInputStream();
                int n;
                while (running && (n = is.read(buf)) > 0) {
                    // Frame-level queueing so back-to-back split messages pace cleanly (2.5s gap after RF TX)
                    List<byte[]> frames = txDec.feed(buf, 0, n);
                    for (byte[] f : frames) {
                        if (f.length < 1) continue;
                        int cmd = f[0] & 0x0F;
                        byte[] body = Arrays.copyOfRange(f, 1, f.length);
                        byte[] encoded = KissCodec.encode(f[0] & 0xFF, body);
                        if (cmd == 0 && f.length >= 2) {
                            txFrames.incrementAndGet();
                            String tnc2 = KissCodec.decodeAx25Tnc2(f, 1, f.length - 1);
                            log("TX (" + encoded.length + "B): " + tnc2);
                            enqueueBleTx(encoded, true, "TX ACK OK (" + encoded.length + "B sent to radio)");
                            updateState();
                        } else {
                            log("TX KISS cmd=" + cmd + " [" + KissCodec.hex(f, 0, f.length) + "]");
                            enqueueBleTx(encoded, false, null);
                        }
                    }
                }
            } catch (IOException ignored) {
            } finally {
                tcpClients.remove(client);
                try { client.close(); } catch (IOException ignored) {}
                if (running) {
                    log("TCP client disconnected (" + tcpClients.size() + " active)");
                    updateState();
                }
            }
        }, "TcpKissClient").start();
    }

    private void updateState() {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null && running) {
            try { nm.notify(NOTIF_ID, buildNotification()); } catch (Throwable ignored) {}
        }
        notifyStateStatic();
    }

    private void createNotifChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID, "AnyTone KISS Bridge", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("Keeps the BLE-to-TCP KISS TNC bridge alive in the background");
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private Notification buildNotification() {
        Intent openIntent = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(
                this, 0, openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        Intent stopIntent = new Intent(this, KissBridgeService.class);
        stopIntent.setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(
                this, 1, stopIntent,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);

        String text = bleState + " • TCP :" + tcpPort
                + " • RX " + rxFrames.get() + " / TX " + txFrames.get();

        Notification.Builder b = (Build.VERSION.SDK_INT >= 26)
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        return b.setContentTitle("AnyTone KISS Bridge")
                .setContentText(text)
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setOngoing(true)
                .setContentIntent(pi)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop", stopPi)
                .build();
    }
}
