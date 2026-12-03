codex# OrcaSlicerPatcher

A simple OrcaSlicer patcher that increases the timeout for uploading large G-code files to Moonraker from 300 to 900 seconds.

> [!WARNING]
> **You use this solution entirely at your own expense and risk.**
>
> The operations described here alter printer configuration files and modify compiled OrcaSlicer program files. An incorrect change, an incompatible software version, or an interrupted operation may cause application errors, file upload problems, or printer malfunctions. Before proceeding, create backups, make sure you know how to restore the original files, and do not make these changes unless you accept the associated risks. The author accepts no responsibility for data loss, damage, downtime, or any other consequences resulting from the use of this solution.

## Why was this program created?

The problem was observed while using an Anycubic Kobra S1 with Rinkhals and sending print jobs directly from OrcaSlicer.

Some projects generate very large G-code files. After such a file is uploaded, Rinkhals and Moonraker need additional time to receive and process it before returning a response to OrcaSlicer. With large files, this operation may take longer than the default timeout.

Increasing the appropriate timeout in Rinkhals gives the device more time to process the file, but it does not solve the entire problem. OrcaSlicer still waits for a response for no more than 300 seconds. Once that limit is exceeded, OrcaSlicer reports an error even if the file has already been uploaded and is still being processed by the printer.

This patcher increases the OrcaSlicer timeout from 300 to 900 seconds. This gives Rinkhals and Moonraker more time to handle a large file and prevents OrcaSlicer from terminating the operation prematurely.

## Changing the metadata parser timeout in Moonraker

In addition to changing the OrcaSlicer timeout, the execution limit for the `mmu_ace_metadata.py` metadata parser was increased on the Moonraker side.

In the following file:

```text
/home/rinkhals/apps/40-moonraker/moonraker.conf
```

the `[file_manager]` section was configured as follows:

```ini
[file_manager]
default_metadata_parser_timeout: 1200
```

The value was increased from 300 to 1200 seconds. This prevents metadata analysis of large G-code files from being interrupted when `mmu_ace_metadata.py` needs more than five minutes to process them.

The two changes address two separate time limits:

- `default_metadata_parser_timeout: 1200` allows Moonraker to finish analysing a large file;
- patching OrcaSlicer to 900 seconds extends the time the application waits for the upload operation and printer response to complete.

Changing the Moonraker configuration alone does not increase the OrcaSlicer timeout. Without the patch, OrcaSlicer may still stop waiting after 300 seconds and report an error even though Moonraker is continuing to process the uploaded file correctly.

## How was the patch location identified?

In the OrcaSlicer source code, the operations that configure both timeouts are located directly next to each other:

```cpp
.timeout_connect(5)
.timeout_max(300)
```

The first value is the connection timeout. The second value is the maximum duration of the entire file upload operation, including the wait for a response.

In the tested OrcaSlicer 2.5.2 x64 build, the compiler generated the following characteristic x64 instructions for these values:

```text
BA 05 00 00 00        mov edx, 5
E8 ?? ?? ?? ??        call ...
...                   instructions between the calls
BA 2C 01 00 00        mov edx, 300
E8 ?? ?? ?? ??        call ...
```

The four bytes following each `E8` contain the relative address of the called function and may differ between builds. The program therefore does not treat them as fixed values.

## How does the patcher work?

The program:

1. Locates the installed `OrcaSlicer.dll` file.
2. Searches for an instruction that sets the value `5`, followed by a function call.
3. Searches nearby for an instruction that sets the value `300`, also followed by a function call.
4. Starts with a distance of `X = 0` bytes between the calls and increases it one byte at a time until a match is found.
5. Displays the detected file offsets and the distance between the instructions.
6. Accepts the result only when the match is unique.
7. Asks whether the user wants to change the timeout from 300 to 900 seconds.

The value `300` is stored as a 32-bit little-endian integer:

```text
2C 01 00 00    300 seconds
84 03 00 00    900 seconds
```

After confirmation, the program creates a backup of the original file:

```text
OrcaSlicer.dll.bak
```

It then changes only the four argument bytes from `300` to `900` and replaces the active DLL. Before applying the change, the program also checks the SHA-256 hashes, the file offset, and the expected bytes.

## Running the patcher

Close OrcaSlicer before running the patcher.

```powershell
python main.py
```

The program automatically asks Windows for administrator privileges because the DLL is normally located in `C:\Program Files\OrcaSlicer`.

You can also specify the DLL manually:

```powershell
python main.py --dll "C:\Program Files\OrcaSlicer\OrcaSlicer.dll"
```

## Important information

- The patcher modifies a compiled DLL file and should be used with care.
- A backup named `OrcaSlicer.dll.bak` is created before the modification.
- If a `.bak` file already exists, the program will not overwrite it and will stop the operation.
- An OrcaSlicer update may restore the original file or change the machine-code layout.
- If the pattern cannot be identified uniquely, the program will not apply the patch.
- After an upload error, check whether the file is already present on the printer before trying again.

This project was created based on an analysis of OrcaSlicer 2.5.2 x64 for Windows. The machine code may differ in other releases, so every new version should be treated as requiring renewed verification.

