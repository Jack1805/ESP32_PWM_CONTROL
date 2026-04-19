# Packaging Notes

These commands assume you are already inside `desktop_app/`.

## Windows

```powershell
python -m pip install -r requirements-build.txt
python -m PyInstaller --noconfirm --clean app_spec.spec
```

Output:

```text
desktop_app/dist/ESP32_C3_PWM_Studio.exe
```

## Linux or macOS

```bash
python3 -m pip install -r requirements-build.txt
python3 -m PyInstaller --noconfirm --clean app_spec.spec
```

## Tips

- Keep `app_spec.spec` in version control. It describes the packaged app entrypoint.
- Build output is regenerated, so `build/` and `dist/` under `desktop_app/` are safe to delete.
- If Windows blocks the executable, sign it or allow it manually for internal use.
