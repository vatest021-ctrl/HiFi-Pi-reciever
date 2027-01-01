# Contributing

Thanks for your interest! Issues and pull requests are welcome.

## Getting set up

No board is needed to develop or test — the suite uses fake PipeWire / BlueZ backends.

```bash
git clone https://github.com/vatest021-ctrl/PI-HiFi-Receiver.git
cd PI-HiFi-Receiver
python3 -m unittest discover -s tests -v
```

To try the web UI locally, see `tests/test_receiver_control.py` (`FakeArbiter`) — it shows how to run `receiver_web` on top of a fake arbiter.

## Guidelines

- Keep services dependency-light: prefer the Python standard library; optional libraries are imported lazily.
- **No hard-coded users, home directories or IP addresses.** Use `%h` in user units, `os.path.expanduser`, or an environment variable documented in `config/receiver.env.example`.
- Add or update a test for every behaviour change; CI must stay green (`bash -n install.sh`, `py_compile`, unit tests).
- UI changes: verify light **and** dark themes, a 360 px wide viewport, keyboard navigation, and that nothing relies on colour alone.
- `install.sh` must stay idempotent.
- User-visible changes go into `CHANGELOG.md`. Documentation lives in `README.md` (English, default) and `docs/README.<lang>.md`; please update translations or mention that they need updating.

## Reporting bugs

Use the issue templates. Please include the board revision (v1.1 / v2.1), Armbian version and kernel (`uname -a`), the relevant `journalctl --user -u <service>` output, and what source/device you were using.
