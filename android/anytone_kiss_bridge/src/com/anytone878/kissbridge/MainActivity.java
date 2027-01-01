package com.anytone878.kissbridge;

import android.Manifest;
import android.app.Activity;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelUuid;
import android.text.InputType;
import android.text.SpannableString;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.text.style.StyleSpan;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Minimal, thumb-friendly UI for the AnyTone D878UV/UVII BLE-to-TCP KISS TNC Bridge.
 */
public class MainActivity extends Activity implements KissBridgeService.Listener {
    private static final int REQ_PERMS = 42;
    private static final String PREFS = "anytone_kiss_prefs";
    private static final String KEY_MAC = "last_mac";
    private static final String KEY_NAME = "last_name";
    private static final String KEY_PORT = "tcp_port";

    private static final class FoundDev {
        final String mac;
        String name;
        int rssi;
        FoundDev(String mac, String name, int rssi) {
            this.mac = mac; this.name = name; this.rssi = rssi;
        }
        @Override
        public String toString() {
            return String.format(Locale.US, "%s  [%s]  (%d dBm)", name, mac, rssi);
        }
    }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Map<String, FoundDev> foundMap = new LinkedHashMap<>();
    private final List<FoundDev> foundList = new ArrayList<>();
    private ArrayAdapter<FoundDev> devAdapter;

    private BluetoothLeScanner scanner;
    private boolean scanning = false;

    private TextView statusView;
    private TextView statsView;
    private EditText portInput;
    private CheckBox showAllCheck;
    private CheckBox rxOnlyCheck;
    private Button scanBtn;
    private Button connectLastBtn;
    private Button stopBtn;
    private TextView logView;
    private ScrollView logScroll;

    private final Runnable stopScanRunnable = this::stopScan;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
        requestMissingPermissions();
        refreshState();
        reloadLog();
    }

    @Override
    protected void onStart() {
        super.onStart();
        KissBridgeService.addListener(this);
        refreshState();
        reloadLog();
    }

    @Override
    protected void onStop() {
        stopScan();
        KissBridgeService.removeListener(this);
        super.onStop();
    }

    private int dp(int v) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private void buildUi() {
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#0B1220"));
        root.setPadding(dp(12), dp(10), dp(12), dp(10));

        // Title + Status card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackgroundColor(Color.parseColor("#132238"));
        card.setPadding(dp(12), dp(10), dp(12), dp(10));

        TextView title = new TextView(this);
        title.setText("AnyTone 878 BLE KISS Bridge");
        title.setTextColor(Color.parseColor("#38BDF8"));
        title.setTextSize(18);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(title);

        statusView = new TextView(this);
        statusView.setTextColor(Color.WHITE);
        statusView.setTextSize(14);
        statusView.setPadding(0, dp(4), 0, 0);
        card.addView(statusView);

        statsView = new TextView(this);
        statsView.setTextColor(Color.parseColor("#94A3B8"));
        statsView.setTextSize(12);
        statsView.setTypeface(Typeface.MONOSPACE);
        statsView.setPadding(0, dp(2), 0, 0);
        card.addView(statsView);

        TextView hint = new TextView(this);
        hint.setText("Radio: BT On + TNC Mode On (APRS RX ch)\n"
                + "APRSdroid: TNC (KISS) -> TCP/IP -> 127.0.0.1:8001\n"
                + "WoAD / BBS: Packet -> KISS over TCP -> 127.0.0.1:8001");
        hint.setTextColor(Color.parseColor("#7DD3FC"));
        hint.setTextSize(11);
        hint.setPadding(0, dp(6), 0, 0);
        card.addView(hint);

        root.addView(card, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        // Row 1: Scan + Show All + TCP Port
        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        row1.setGravity(Gravity.CENTER_VERTICAL);
        row1.setPadding(0, dp(8), 0, dp(4));

        scanBtn = new Button(this);
        scanBtn.setText("Scan BLE");
        scanBtn.setOnClickListener(v -> {
            if (scanning) stopScan();
            else startScan();
        });
        row1.addView(scanBtn);

        showAllCheck = new CheckBox(this);
        showAllCheck.setText("All BLE");
        showAllCheck.setTextColor(Color.LTGRAY);
        showAllCheck.setPadding(dp(4), 0, dp(8), 0);
        row1.addView(showAllCheck);

        TextView portLbl = new TextView(this);
        portLbl.setText("TCP:");
        portLbl.setTextColor(Color.LTGRAY);
        row1.addView(portLbl);

        portInput = new EditText(this);
        portInput.setInputType(InputType.TYPE_CLASS_NUMBER);
        portInput.setText(String.valueOf(prefs.getInt(KEY_PORT, 8001)));
        portInput.setTextColor(Color.WHITE);
        portInput.setMinWidth(dp(64));
        row1.addView(portInput);

        root.addView(row1);

        // Row 2: Connect Last + Stop Bridge
        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);

        connectLastBtn = new Button(this);
        connectLastBtn.setText("Connect Last");
        connectLastBtn.setOnClickListener(v -> {
            String mac = prefs.getString(KEY_MAC, "");
            String name = prefs.getString(KEY_NAME, mac);
            if (mac.isEmpty()) {
                Toast.makeText(this, "Tap Scan BLE and select your radio first", Toast.LENGTH_SHORT).show();
                return;
            }
            startBridge(mac, name);
        });
        row2.addView(connectLastBtn, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        stopBtn = new Button(this);
        stopBtn.setText("Stop Bridge");
        stopBtn.setOnClickListener(v -> {
            Intent i = new Intent(this, KissBridgeService.class);
            i.setAction(KissBridgeService.ACTION_STOP);
            startService(i);
        });
        row2.addView(stopBtn, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        root.addView(row2);

        // Row 3: Utility buttons (Ping TXDelay, KISS Exit, Clear Log)
        LinearLayout row3 = new LinearLayout(this);
        row3.setOrientation(LinearLayout.HORIZONTAL);

        Button pingBtn = new Button(this);
        pingBtn.setText("Test Link");
        pingBtn.setTextSize(12);
        pingBtn.setOnClickListener(v -> {
            KissBridgeService s = KissBridgeService.getInstance();
            if (s != null && KissBridgeService.isBleReady()) {
                s.sendTxDelayTest(35);
            } else {
                Toast.makeText(this, "Connect to radio first", Toast.LENGTH_SHORT).show();
            }
        });
        row3.addView(pingBtn, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        Button exitBtn = new Button(this);
        exitBtn.setText("Radio TNC Off");
        exitBtn.setTextSize(12);
        exitBtn.setOnClickListener(v -> {
            KissBridgeService s = KissBridgeService.getInstance();
            if (s != null && KissBridgeService.isBleReady()) {
                s.sendKissExit();
            } else {
                Toast.makeText(this, "Connect to radio first", Toast.LENGTH_SHORT).show();
            }
        });
        row3.addView(exitBtn, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        Button clrBtn = new Button(this);
        clrBtn.setText("Clear Log");
        clrBtn.setTextSize(12);
        clrBtn.setOnClickListener(v -> {
            KissBridgeService.clearLog();
            logView.setText("");
        });
        row3.addView(clrBtn, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        root.addView(row3);

        // Discovered radios list
        TextView devLbl = new TextView(this);
        devLbl.setText("Discovered Radios (tap to connect):");
        devLbl.setTextColor(Color.parseColor("#94A3B8"));
        devLbl.setTextSize(12);
        devLbl.setPadding(0, dp(6), 0, dp(2));
        root.addView(devLbl);

        ListView lv = new ListView(this);
        lv.setBackgroundColor(Color.parseColor("#111A2B"));
        devAdapter = new ArrayAdapter<FoundDev>(this, android.R.layout.simple_list_item_1, foundList) {
            @Override
            public View getView(int position, View convertView, android.view.ViewGroup parent) {
                View v = super.getView(position, convertView, parent);
                TextView tv = v.findViewById(android.R.id.text1);
                if (tv != null) {
                    tv.setTextColor(Color.WHITE);
                    tv.setTextSize(13);
                    tv.setTypeface(Typeface.MONOSPACE);
                }
                return v;
            }
        };
        lv.setAdapter(devAdapter);
        lv.setOnItemClickListener((parent, view, position, id) -> {
            FoundDev d = foundList.get(position);
            stopScan();
            startBridge(d.mac, d.name);
        });
        root.addView(lv, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(88)));

        // Live packet log header + RX-only filter
        LinearLayout logHdr = new LinearLayout(this);
        logHdr.setOrientation(LinearLayout.HORIZONTAL);
        logHdr.setGravity(Gravity.CENTER_VERTICAL);
        logHdr.setPadding(0, dp(4), 0, dp(2));

        TextView logLbl = new TextView(this);
        logLbl.setText("Live Packet Log (RX=cyan, TX=green):");
        logLbl.setTextColor(Color.parseColor("#94A3B8"));
        logLbl.setTextSize(12);
        logHdr.addView(logLbl, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        rxOnlyCheck = new CheckBox(this);
        rxOnlyCheck.setText("RX only");
        rxOnlyCheck.setTextColor(Color.parseColor("#38BDF8"));
        rxOnlyCheck.setTextSize(12);
        rxOnlyCheck.setOnCheckedChangeListener((b, checked) -> reloadLog());
        logHdr.addView(rxOnlyCheck);

        root.addView(logHdr);

        logScroll = new ScrollView(this);
        logScroll.setBackgroundColor(Color.parseColor("#060A12"));
        logView = new TextView(this);
        logView.setTextColor(Color.parseColor("#CBD5E1"));
        logView.setTextSize(11);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setPadding(dp(8), dp(6), dp(8), dp(6));
        logScroll.addView(logView);
        root.addView(logScroll, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);
    }

    private List<String> missingPermissions() {
        List<String> req = new ArrayList<>();
        if (Build.VERSION.SDK_INT >= 31) {
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED)
                req.add(Manifest.permission.BLUETOOTH_SCAN);
            if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED)
                req.add(Manifest.permission.BLUETOOTH_CONNECT);
        } else {
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED)
                req.add(Manifest.permission.ACCESS_FINE_LOCATION);
        }
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
                req.add(Manifest.permission.POST_NOTIFICATIONS);
        }
        return req;
    }

    private boolean requestMissingPermissions() {
        List<String> req = missingPermissions();
        if (!req.isEmpty()) {
            requestPermissions(req.toArray(new String[0]), REQ_PERMS);
            return false;
        }
        return true;
    }

    private int getPortValue() {
        try {
            int p = Integer.parseInt(portInput.getText().toString().trim());
            if (p >= 1024 && p <= 65535) return p;
        } catch (NumberFormatException ignored) {}
        return 8001;
    }

    private void startBridge(String mac, String name) {
        if (!requestMissingPermissions()) {
            Toast.makeText(this, "Grant Bluetooth permissions first", Toast.LENGTH_SHORT).show();
            return;
        }
        int port = getPortValue();
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putString(KEY_MAC, mac)
                .putString(KEY_NAME, name)
                .putInt(KEY_PORT, port)
                .apply();

        Intent i = new Intent(this, KissBridgeService.class);
        i.setAction(KissBridgeService.ACTION_START);
        i.putExtra(KissBridgeService.EXTRA_MAC, mac);
        i.putExtra(KissBridgeService.EXTRA_NAME, name);
        i.putExtra(KissBridgeService.EXTRA_PORT, port);
        if (Build.VERSION.SDK_INT >= 26) {
            startForegroundService(i);
        } else {
            startService(i);
        }
        refreshState();
    }

    private void startScan() {
        if (!requestMissingPermissions()) return;
        BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
        BluetoothAdapter adapter = bm != null ? bm.getAdapter() : null;
        if (adapter == null || !adapter.isEnabled()) {
            Toast.makeText(this, "Turn Phone Bluetooth ON first", Toast.LENGTH_SHORT).show();
            return;
        }
        scanner = adapter.getBluetoothLeScanner();
        if (scanner == null) {
            Toast.makeText(this, "BLE Scanner unavailable", Toast.LENGTH_SHORT).show();
            return;
        }
        foundMap.clear();
        foundList.clear();
        devAdapter.notifyDataSetChanged();
        scanning = true;
        scanBtn.setText("Stop Scan");
        try {
            ScanSettings settings = new ScanSettings.Builder()
                    .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
                    .build();
            scanner.startScan(null, settings, scanCallback);
            ui.removeCallbacks(stopScanRunnable);
            ui.postDelayed(stopScanRunnable, 12000);
        } catch (SecurityException se) {
            scanning = false;
            scanBtn.setText("Scan BLE");
            Toast.makeText(this, "BLE scan permission denied", Toast.LENGTH_SHORT).show();
        }
    }

    private void stopScan() {
        ui.removeCallbacks(stopScanRunnable);
        if (scanning && scanner != null) {
            try { scanner.stopScan(scanCallback); } catch (Throwable ignored) {}
        }
        scanning = false;
        if (scanBtn != null) scanBtn.setText("Scan BLE");
    }

    private boolean isAnytoneCandidate(ScanResult res, String name) {
        if (showAllCheck.isChecked()) return true;
        if (name != null && name.toUpperCase(Locale.US).startsWith("ELET_")) return true;
        if (res.getScanRecord() != null && res.getScanRecord().getServiceUuids() != null) {
            for (ParcelUuid pu : res.getScanRecord().getServiceUuids()) {
                if (KissBridgeService.SVC_UUID.equals(pu.getUuid())) return true;
            }
        }
        return false;
    }

    private final ScanCallback scanCallback = new ScanCallback() {
        @Override
        public void onScanResult(int callbackType, ScanResult result) {
            BluetoothDevice dev = result.getDevice();
            if (dev == null) return;
            String name = null;
            try { name = dev.getName(); } catch (SecurityException ignored) {}
            if ((name == null || name.isEmpty()) && result.getScanRecord() != null) {
                name = result.getScanRecord().getDeviceName();
            }
            if (!isAnytoneCandidate(result, name)) return;
            String dispName = (name != null && !name.isEmpty()) ? name : "BLE Device";
            String mac = dev.getAddress();
            int rssi = result.getRssi();
            ui.post(() -> {
                FoundDev fd = foundMap.get(mac);
                if (fd == null) {
                    fd = new FoundDev(mac, dispName, rssi);
                    foundMap.put(mac, fd);
                    foundList.add(fd);
                } else {
                    fd.name = dispName;
                    fd.rssi = rssi;
                }
                devAdapter.notifyDataSetChanged();
            });
        }
    };

    private void refreshState() {
        ui.post(() -> {
            String state = KissBridgeService.getBleState();
            boolean ready = KissBridgeService.isBleReady();
            statusView.setText("BLE: " + state);
            statusView.setTextColor(ready ? Color.parseColor("#4ADE80")
                    : KissBridgeService.isRunning() ? Color.parseColor("#FACC15")
                    : Color.parseColor("#F87171"));

            String tcp = KissBridgeService.isTcpListening()
                    ? ("127.0.0.1:" + KissBridgeService.getTcpPort()
                       + " (" + KissBridgeService.getClientCount() + " app)")
                    : "stopped";
            statsView.setText(String.format(Locale.US,
                    "TCP: %s | RX %d (%dB) | TX %d (%dB)",
                    tcp, KissBridgeService.getRxFrames(), KissBridgeService.getRxBytes(),
                    KissBridgeService.getTxFrames(), KissBridgeService.getTxBytes()));

            SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
            String lastName = prefs.getString(KEY_NAME, "");
            connectLastBtn.setText(lastName.isEmpty() ? "Connect Last" : ("Connect " + lastName));
            stopBtn.setEnabled(KissBridgeService.isRunning());
        });
    }

    private boolean shouldShowLine(String line) {
        if (rxOnlyCheck != null && rxOnlyCheck.isChecked()) {
            return line.contains(" RX:");
        }
        return true;
    }

    private CharSequence styleLine(String line) {
        SpannableString ss = new SpannableString(line + "\n");
        int color = Color.parseColor("#CBD5E1");
        boolean bold = false;
        if (line.contains(" RX:")) {
            color = Color.parseColor("#38BDF8");
            bold = true;
        } else if (line.contains(" TX (") || line.contains(" TX:")) {
            color = Color.parseColor("#4ADE80");
        } else if (line.contains(" TX ACK OK") || line.contains(" TEST OK") || line.contains(" READY:")) {
            color = Color.parseColor("#86EFAC");
        } else if (line.contains(" ERR:")) {
            color = Color.parseColor("#F87171");
            bold = true;
        } else if (line.contains(" WARN:")) {
            color = Color.parseColor("#FACC15");
        }
        ss.setSpan(new ForegroundColorSpan(color), 0, ss.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        if (bold) {
            ss.setSpan(new StyleSpan(Typeface.BOLD), 0, ss.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        return ss;
    }

    private void reloadLog() {
        ui.post(() -> {
            SpannableStringBuilder sb = new SpannableStringBuilder();
            for (String line : KissBridgeService.getLogSnapshot()) {
                if (shouldShowLine(line)) {
                    sb.append(styleLine(line));
                }
            }
            logView.setText(sb);
            logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
        });
    }

    @Override
    public void onStateChanged() {
        refreshState();
    }

    @Override
    public void onLogLine(String line) {
        ui.post(() -> {
            if (!shouldShowLine(line)) return;
            logView.append(styleLine(line));
            logScroll.post(() -> logScroll.fullScroll(View.FOCUS_DOWN));
        });
    }
}
