# snake mod — agent notes
Easter egg: hold # for more than 5 s in standby. **Keep it out of `README.md` and `docs/`** (owner's wish). In every image by default (`DEFAULT_MODS` in `modbuild.py`); `--no-snake` leaves it out. Stands alone, no other mod needed.

- Keys: knob CW / Down = right, CCW / Up = left, from the snake's point of view. Exit leaves, Menu restarts after a game over, PTT leaves and transmits.
- RAM: 0 of the mod pool, 112 B of boot RAM (zeroed at boot = closed, so no init or magic). The body is a ring of 2-bit directions, tail to head; occupancy is found by walking it.
- **Stock has no long press for #** (`keypad_scan` posts it once, on the press), so `snake_tick` times `key_matrix_now` itself. That press opens stock's zone list (screen 0x0F) first; `quick_picker_close` takes it down before the game opens.
- Tasks: p14 is the only writer of the game state, p10 only sets flags and queues turns, p12 draws. Screen changes go through p10: `ask()` posts a key and blocks until `snake_key` has handled it.
- Refuses to open: keypad locked (`radio_settings[0x4E]`), TX, scan, factory test, any screen but 0 and 0x0F. Reception goes on underneath; a stock screen ends the game, a popup pauses it. A game over left alone returns to standby after 30 s (screen 0x22 pauses `battery_monitor_step`).
- p10/p12 hooks are chained with `scope` (same screen ID 0x22; each acts only while its own state says open). A new mod on those sites must chain too, or it can't be built without `--no-snake`.
- **Testing:** `radio.py key` can't hold a key. On hardware, poke `ask` (struct offset 2 in the boot-RAM slice, see `radio.py mods`) = 1, then `key 0x0C`. The build test draws rectangles and runs the byte-level LCD bus only for a few frames (slow to emulate); `D878_SNAKE_FULL=1` plays the board to the end from the start (selftest does).
