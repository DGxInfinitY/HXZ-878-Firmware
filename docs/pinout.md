# MCU pin map (AT-D878UV)

Every GPIO the V4.00 firmware configures or touches. Behaviour and traps of each device are in
`OVERVIEW.md` ("Hardware"); this file only says which pin does what.

Evidence: **HW** = seen on a real radio, **code** = clear from the firmware, **?** = role inferred or
unknown. The UVII hasn't been checked pin by pin. "Pull-up" inputs are active low unless noted.

`GPIO_*` calls take a pin *mask*, not a number: `1` = pin 0, `2` = pin 1, `8` = pin 3.

**No SWD while the app runs:** `gpio_init` (GPIO init) disables the debug port (`AFIO_MAPR` SWJ_CFG =
100, read back live) and reuses PA13/PA14 as inputs. To attach a debugger, connect under reset or stay
in the bootloader.

## Power, analog, audio

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PC3 | out | Power-hold latch, high = held. Raised at the end of `main`; low powers the radio off. An MCU reset (watchdog or software) lets go of it too: with the switch on the radio starts again, as after a power cycle, and has lost its clock | HW |
| PA0 | in, pull-up | Power switch sense, **high = off**. `power_switch_poll` | HW |
| PA1 | out | Bluetooth / APRS board power, high = on (`bt_power_apply`). With an APRS board it stays on when BT is disabled | code |
| PC0 | ADC1 ch10 | RX audio, before squelch | HW |
| PC1 | ADC1 ch11 | Battery voltage | code |
| PC2 | ADC1 ch12 | Volume knob; `battery_monitor_step` turns it into the volume level | code |
| PA4 | DAC ch1 | TX power control (`apc_dac_write`) | code |
| PA5 | DAC ch2 | Frequency trim: outputs the FQCU calibration value (`dac_ch2_write`) | code |
| PA6 | TIM3 CH1 PWM | RX tracking filter (`frontend_tune_pwm_write`) | code |
| PB9 | TIM4 CH4 PWM | Tones and AFSK, summed into the audio path; analog when idle | HW |
| PA7 | out | Speaker amp, high = on | HW |
| PE0 | out | Goes high with RX audio (`rx_audio_route_update`), low for beeps and TX. Role ?. Not a main supply switch as on the AT-D578UV: it is low in standby with the radio running | ? |
| PC13 | out | Probably the mic source: high = Bluetooth mic, low = built-in | ? |

## Radio

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PB3 / PB4 / PB5 | bit-banged | AT1846S SCLK / SDIO / SEN | HW |
| PC4 | out | TX path enable: raised first when keying, dropped last | code |
| PE6 | out | PA enable: raised just before the power DAC is set, dropped first | code |
| PD0 | in, pull-up, EXTI0 | TX slot gate from the SCT3258 in digital TX: high = ramp the PA up, low = ramp down. Probably the chip's PIO3 (RF_TIMING, 60 ms slot timing) | code |

## SCT3258 baseband

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PD8–PD15 | bidirectional | HPI data | HW |
| PD2 / PD3 / PD4 | out | HPI chip select / write / read, active low | HW |
| PD5 | in, pull-up | HPI data ready (HOBIB), active low (`hpi_hobib_low`). Also low from chip reset until its loader runs | HW |
| PD7 | out | Soft restart: a 200 µs high pulse makes the running chip boot again and send its boot ack, with no new boot block (`sct_soft_restart_pin_set`, `sct_init_step` 2). Which chip pin it drives is unknown | code |
| PD1 | out | Wake pulse (`sct_wake_pin_set`). By the datasheet only INT0 wakes the chip from sleep, so this is INT0 | code |
| PC7 | out | High while the chip sleeps (`sct_sleep_enter` / `sct_wake`) | code |
| PD6 | out | Hardware reset (RSTN), low = reset. High 100 ms, low 500 ms, high (`sct_hw_reset_begin` / `sct_hw_reset_release`), as the datasheet asks | code |
| PA8, PC6 | out | Chip enables: both go high just before the reset and low at power-off. Probably supplies; RadioFoundry reports PA8 as the baseband supply enable on the AT-D578UV | ? |
| PC12 | out, then in with pull-down | PIO1, the host bus strap: low while RSTN rises = Intel mode, then released (`sct_hpi_strap_release`). Reads high while running | code |

## Display, storage, USB

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PE7–PE14 | out | LCD data, **shared with the keypad columns** | HW |
| PB10 / PB11 / PB12 / PB13 | out | LCD D/CX / RST / CS / WR | HW |
| PB11 at boot | in, pull-down | Sampled before the LCD starts (`backlight_strap_read`); selects one of two backlight tables, so probably a panel type strap | code |
| PB0 | TIM8 CH2N PWM | LCD backlight, high = on (`backlight_on`) | HW |
| PB8 / PB14 / PB15 / PA15 | bit-banged | SPI NAND CS / CLK / MOSI / MISO. Fast reads use PB15 as a second data line | HW (CS), code |
| PA11 / PA12 | USB peripheral | USB D− / D+ | HW |
| PE2 | out | USB connect (pull-up enable), high = connected | code |

## Controls and LEDs

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PA10 | in, pull-up | PTT | HW |
| PE1 | in, pull-up | PF1 (side) | code |
| PA14 | in, pull-up | PF2 (side) | code |
| PB2 | in, pull-up | PF3 (side), and keypad row 3 | HW |
| PC5 / PB1 | in, pull-up | Keypad rows 1 and 2 | code |
| PC8 / PC9 | in, pull-up, EXTI8 on PC8 | Channel knob (rotary encoder) | HW |
| PE3 / PE4 / PE5 | out | Status LED green / blue / red, high = on | HW |
| PA13 | in, pull-down | Must read low or the firmware ignores PTT, PF1 and PF2. Role ? (accessory detect?) | ? |

Keypad matrix (`keypad_matrix_read`): a column is driven low, a pressed key pulls its row low. Values
are key codes, named in `docs/ui.md`.

| Row | PE7 | PE8 | PE9 | PE10 | PE11 | PE12 | PE13 | PE14 |
|---|---|---|---|---|---|---|---|---|
| PC5 | 0x02 | 0x03 | 0x04 | 0x05 | 0x06 | 0x07 | 0x01 | 0x0B |
| PB1 | 0x0D | 0x0F | 0x10 | 0x08 | 0x09 | 0x0A | 0x0C | 0x0E |
| PB2 | 0x13 (P1) | 0x14 (P2) | | | | | | |

## Peripherals

| Pin | Direction | Function | Evidence |
|---|---|---|---|
| PB6 / PB7 | bit-banged | I2C clock / data: RDA5802-family FM (0x20), MMA8653FC accelerometer (0x3A) | HW |
| PA9 | in, pull-up, EXTI9 | Accelerometer interrupt; `accel_poll_tilt` reads the chip after it fires | code |
| PA2 / PA3 | USART2 TX / RX | GPS module | HW |
| PC10 / PC11 | UART4 TX / RX | Bluetooth / APRS board | code |
| PE15 | in, pull-up or pull-down | Bluetooth / APRS board line. The firmware only switches its pull: up for APRS transmit types 2 and above, else down | ? |
| PC14 / PC15 | in, pull-up | Nothing reads them, but both read low, so something pulls them down | ? |

## Other AnyTone models

RadioFoundry has an [AT-D868UV pin map](https://radiofoundry.org/zh/docs/spec/hardware-anytone), read from
firmware and not confirmed on a radio. The buses match this radio. Don't carry these over:

| Pin | AT-D868UV, per RadioFoundry | AT-D878UV |
|---|---|---|
| PA7 | Speaker mute, high = muted | Speaker amp, high = on (HW) |
| PE15 | LCD read strobe, held high | Input on the Bluetooth / APRS board |
| PE0 | Switched supply rail | Follows RX audio, low in standby |
