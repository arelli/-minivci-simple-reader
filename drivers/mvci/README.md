# Open-source Mini-VCI J2534 driver

A J2534 (pass-thru) driver for XHorse **Mini-VCI** cables and their clones (the cable usually sold for
Toyota Techstream), so the cable works without the vendor's driver package.

* Original project: [falcon35180/MVCI-J2534](https://github.com/falcon35180/MVCI-J2534), MIT licence
  ([LICENSE](LICENSE)). The DES code has its own licence ([LICENSE-des](LICENSE-des)).
* `bin/mvci32.dll` and `bin/mvci64.dll` are built from `src/` by the GitHub Actions workflow
  (MinGW cross-compiler); the copies in the repository are for running from source.

## Changes from the original

1. **64-bit structure layout fixed.** The header packed the J2534 structures with no padding, so in a 64-bit
   build `SCONFIG_LIST` / `SBYTE_ARRAY` pointers were read from the wrong offset and `SET_CONFIG` /
   5-baud init crashed. The structures now use the standard layout (`j2534_v0404.h`).
2. **`GET_CONFIG` / `SET_CONFIG` with several parameters** read every parameter after the first from the
   wrong address (`sConfigList[i].ConfigPtr` instead of `sConfigList->ConfigPtr[i]`).
3. **Filter size check** used the pattern size for the mask and flow-control messages.
4. **Received packets** are bounds-checked so a short or oversized reply cannot overrun the buffer.
5. **Settings from environment variables** `MVCI_COMPORT`, `MVCI_USED2XX`, `MVCI_USBDESCRIPTION`
   (checked before the registry), so the app can pick the COM port without admin rights.

## Build

```
i686-w64-mingw32-gcc   -O2 -static-libgcc -shared -Wl,--subsystem,windows,--enable-stdcall-fixup,--kill-at -o mvci32.dll mvci32.c des_crypt.c des.c mvci32.def -lshlwapi
x86_64-w64-mingw32-gcc -O2 -static-libgcc -shared -Wl,--subsystem,windows,--enable-stdcall-fixup,--kill-at -o mvci64.dll mvci32.c des_crypt.c des.c mvci32.def -lshlwapi
```
