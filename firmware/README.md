# firmware/

Put your own copy of the stock AnyTone firmware here. It is **not** distributed with this repo.

    python3 scripts/get_firmware.py --download
    python3 scripts/get_firmware.py <the vendor .zip or an extracted folder>

fetches (or copies) and hash-checks the files the harness is built against:

| Model | Files | Package |
|---|---|---|
| AT-D878UV | `D878UV_V4.00_20250725.CDD/.CDI/.spi` | D878UV V4.00 (2025-07-25) |
| AT-D878UVII | `D878UVII_V4.00_20250725.CDD/.CDI/.spi` | D878UVII V4.00 (2025-07-25) |
| SCT3258 baseband (optional) | `SCT3258TD_UpdateFlash_V2_01_07BA.hex` | Base Band IC 3258 update (2019-08-22) |

The packages come from BridgeCom, an AnyTone distributor. Their pages can change at any time; if
`--download` fails, download the package by hand and pass the zip to the script:

- D878UV: <https://support.bridgecomsystems.com/anytone-878-v1-model-cps-firmware-downloads>
- D878UVII: <https://support.bridgecomsystems.com/anytone-878-v2-model-cps-firmware-downloads>

Every address in `annotations/` and every patch targets these exact builds; other
versions are rejected by hash.
