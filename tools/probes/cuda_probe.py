#!/usr/bin/env python3
"""Small CUDA driver smoke test; no model, inference or persistent GPU state."""

import ctypes as c
import json
import sys


def main():
    driver = c.CDLL("libcuda.so.1")

    def call(name, *args):
        result = getattr(driver, name)(*args)
        if result:
            raise RuntimeError(f"{name} failed with CUDA error {result}")

    call("cuInit", 0)
    count = c.c_int()
    call("cuDeviceGetCount", c.byref(count))
    if count.value < 1:
        raise RuntimeError("No CUDA devices")
    device = c.c_int()
    call("cuDeviceGet", c.byref(device), 0)
    name = c.create_string_buffer(256)
    call("cuDeviceGetName", name, len(name), device)
    context = c.c_void_p()
    call("cuCtxCreate_v2", c.byref(context), 0, device)
    ptr = c.c_uint64()
    try:
        payload = b"NewsRS CUDA smoke test"
        source = c.create_string_buffer(payload)
        destination = c.create_string_buffer(len(payload))
        call("cuMemAlloc_v2", c.byref(ptr), c.c_size_t(len(payload)))
        call("cuMemcpyHtoD_v2", ptr, source, c.c_size_t(len(payload)))
        call("cuMemcpyDtoH_v2", destination, ptr, c.c_size_t(len(payload)))
        if destination.raw != payload:
            raise RuntimeError("CUDA round trip did not match")
        print(json.dumps({"device_count": count.value, "device": name.value.decode(),
                          "cuda_memory_roundtrip": "pass"}))
    finally:
        if ptr.value:
            call("cuMemFree_v2", ptr)
        call("cuCtxDestroy_v2", context)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
