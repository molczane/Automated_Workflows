# Windows file flush correction

The earlier Lab 06 build reopened a temporary GeoTIFF in read mode and then tried to flush it with `os.fsync`. The Windows run reported `OSError: [Errno 9] Bad file descriptor` before publication. The corrected runner opens the existing file in binary update mode so it can flush without truncating it. The CLI also reports the error and log path for the latest attempt.

This repository includes the corrected code. For a new workspace follow [the README](../README.md). For an older workspace, keep the catalogue, earlier plans, and logs so the original failure stays visible. The new code has a different runtime fingerprint, so freeze a new manifest from the editable configuration before running it.

The release checks enforce the Windows writable handle requirement during real raster processing. The [validation record](../VALIDATION.md) describes what was tested. [Microsoft FlushFileBuffers documentation](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers)
