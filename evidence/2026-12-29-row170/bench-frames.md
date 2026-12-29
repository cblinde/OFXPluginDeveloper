| Plug-in | Size | Path | Median ms | p90 | p99 | FPS | GB/s | VRAM MiB | Transfer ms | Sync ms |
|---|---|---|---|---|---|---|---|---|---|---|
| ReferenceGain (CPU) | 1920x1080 | unlabelled | 3.435 | 3.794 | 3.900 | 291.1 | 19.3 | n/a | n/a | n/a |
| ReferenceGain (CPU) | 3840x2160 | unlabelled | 12.021 | 12.641 | 13.579 | 83.2 | 22.1 | n/a | n/a | n/a |
| ReferenceGain (CPU) | 7680x4320 | unlabelled | 51.635 | 57.319 | 58.292 | 19.4 | 20.6 | n/a | n/a | n/a |
| MinimalCudaGain | 1920x1080 | CUDA_ONLY - no independent CPU work to overlap | 3.189 | 3.706 | 3.865 | 313.6 | 20.8 | 64 (driver) | 2.960 | 0.186 |
| MinimalCudaGain | 3840x2160 | CUDA_ONLY - no independent CPU work to overlap | 12.814 | 15.236 | 15.688 | 78.0 | 20.7 | 256 (driver) | 11.733 | 0.781 |
| MinimalCudaGain | 7680x4320 | CUDA_ONLY - no independent CPU work to overlap | 50.620 | 56.181 | 63.597 | 19.8 | 21.0 | 1016 (driver) | 48.257 | 3.165 |
| OpenCLGain | 1920x1080 | OpenCL - the host's OpenCL queue | 12.582 | 13.052 | 13.945 | 79.5 | 5.3 | n/a | n/a | n/a |
| OpenCLGain | 3840x2160 | OpenCL - the host's OpenCL queue | 45.762 | 49.326 | 51.477 | 21.9 | 5.8 | n/a | n/a | n/a |
| OpenCLGain | 7680x4320 | OpenCL - the host's OpenCL queue | 196.024 | 205.188 | 212.230 | 5.1 | 5.4 | n/a | n/a | n/a |

VRAM: `(driver)` is `cuMemGetInfo`'s free-memory delta around the run; a bare number is nvidia-smi's per-process figure; `*` is the machine-wide delta, an upper bound that can include another application; `n/a` means neither answered.
Transfer/Sync: CUDA stream rows only, median of a separate pass after the steady loop; Sync is host wall time in cudaEventSynchronize waiting for the plug-in kernel, Transfer is the destination D2H copy GPU time from CUDA events after it; `n/a` means not measured.
