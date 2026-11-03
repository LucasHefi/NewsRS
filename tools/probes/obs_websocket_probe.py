#!/usr/bin/env python3
"""OBS probe. Optional scene/record tests are only for disposable OBS instances."""
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import time


def read_exact(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise RuntimeError("WebSocket closed")
        data += chunk
    return data


def receive(sock):
    header = read_exact(sock, 2)
    if header[0] & 15 != 1 or not header[0] & 128:
        raise RuntimeError("Unexpected WebSocket frame")
    length = header[1] & 127
    if length == 126:
        length = struct.unpack("!H", read_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(sock, 8))[0]
    if header[1] & 128 or length > 1048576:
        raise RuntimeError("Unexpected WebSocket frame length or mask")
    return json.loads(read_exact(sock, length))


def send(sock, message):
    payload = json.dumps(message).encode()
    mask = os.urandom(4)
    length = len(payload)
    header = bytes([0x81, 0x80 | length]) if length < 126 else bytes([0x81, 0xfe]) + struct.pack("!H", length)
    sock.sendall(header + mask + bytes(value ^ mask[i % 4] for i, value in enumerate(payload)))


def main():
    config = json.loads(sys.stdin.readline())
    if 'test_vst_path' in config or 'test_record_directory' in config:
        print('OBS mutation probes disabled: profile and portal isolation must be proven first.', file=sys.stderr)
        return 2
    with socket.create_connection(("127.0.0.1", int(config["port"])), timeout=5) as sock:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{config['port']}\r\n"
                      f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        # Read byte by byte so a coalesced Hello frame is never discarded.
        response = b""
        while not response.endswith(b"\r\n\r\n") and len(response) < 16384:
            response += read_exact(sock, 1)
        expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        lines = response.split(b"\r\n")
        headers = {name.strip().lower(): value.strip() for line in lines[1:] if b":" in line
                   for name, value in [line.split(b":", 1)]}
        if not response.startswith(b"HTTP/1.1 101") or headers.get(b"sec-websocket-accept") != expected:
            raise RuntimeError("WebSocket handshake failed")
        hello = receive(sock)
        if hello.get("op") != 0 or "authentication" not in hello["d"]:
            raise RuntimeError("OBS did not request authentication")
        auth = hello["d"]["authentication"]
        secret = base64.b64encode(hashlib.sha256((config["password"] + auth["salt"]).encode()).digest()).decode()
        token = base64.b64encode(hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        send(sock, {"op": 1, "d": {"rpcVersion": 1, "authentication": token, "eventSubscriptions": 0}})
        if receive(sock).get("op") != 2:
            raise RuntimeError("OBS authentication failed")
        def request_obs(request, data=None):
            payload = {"requestType": request, "requestId": request}
            if data is not None:
                payload["requestData"] = data
            send(sock, {"op": 6, "d": payload})
            reply = receive(sock)
            while reply.get("op") == 5:
                reply = receive(sock)
            if reply.get("op") != 7 or reply["d"]["requestId"] != request or not reply["d"]["requestStatus"]["result"]:
                raise RuntimeError(f"OBS {request} failed: {reply}")
            return reply["d"].get("responseData", {})

        results = {name: request_obs(name) for name in ("GetVersion", "GetStreamStatus", "GetSourceFilterKindList",
                                                          "GetInputKindList", "GetSceneList", "GetInputList")}
        version = results["GetVersion"]
        summary = {"obsVersion": version["obsVersion"],
                   "obsWebSocketVersion": version["obsWebSocketVersion"],
                   "rpcVersion": version["rpcVersion"],
                   "outputActive": results["GetStreamStatus"]["outputActive"],
                   "browser_source_available": "browser_source" in results["GetInputKindList"]["inputKinds"],
                   "vlc_source_available": "vlc_source" in results["GetInputKindList"]["inputKinds"],
                   "ffmpeg_source_available": "ffmpeg_source" in results["GetInputKindList"]["inputKinds"],
                   "scene_count": len(results["GetSceneList"]["scenes"]),
                   "input_count": len(results["GetInputList"]["inputs"]),
                   "vst_filters": [item for item in results["GetSourceFilterKindList"]["sourceFilterKinds"]
                                   if "vst" in str(item).lower()]}
        if "test_vst_path" in config:
            request_obs("CreateScene", {"sceneName": "NewsRS test"})
            request_obs("CreateInput", {"sceneName": "NewsRS test", "inputName": "NewsRS test source",
                                        "inputKind": "ffmpeg_source", "inputSettings": {}})
            request_obs("CreateSourceFilter", {"sourceName": "NewsRS test source", "filterName": "NewsRS VST test",
                                               "filterKind": "vst_filter", "filterSettings": {
                                                   "plugin_path": config["test_vst_path"]}})
            settings = request_obs("GetSourceFilter", {"sourceName": "NewsRS test source", "filterName": "NewsRS VST test"})
            summary["filter_path_matches"] = settings["filterSettings"]["plugin_path"] == config["test_vst_path"]
        if config.get("test_record_directory"):
            kinds = request_obs("GetInputKindList")["inputKinds"]
            color_kind = next((kind for kind in ("color_source_v3", "color_source_v2", "color_source") if kind in kinds), None)
            if not color_kind:
                raise RuntimeError("OBS has no synthetic color source")
            request_obs("CreateScene", {"sceneName": "NewsRS recording test"})
            request_obs("CreateInput", {"sceneName": "NewsRS recording test", "inputName": "NewsRS color test",
                                        "inputKind": color_kind, "inputSettings": {"width": 640, "height": 360}})
            request_obs("SetCurrentProgramScene", {"sceneName": "NewsRS recording test"})
            for category, name, value in (("Output", "Mode", "Simple"),
                                          ("SimpleOutput", "RecQuality", "Small"),
                                          ("SimpleOutput", "RecEncoder", "nvenc"),
                                          ("SimpleOutput", "RecFormat2", "mkv")):
                request_obs("SetProfileParameter", {"parameterCategory": category, "parameterName": name,
                                                    "parameterValue": value})
            request_obs("SetRecordDirectory", {"recordDirectory": config["test_record_directory"]})
            request_obs("StartRecord")
            is_active = False
            try:
                for _ in range(50):
                    recording = request_obs("GetRecordStatus")
                    if recording.get("outputActive"):
                        is_active = True
                        break
                    time.sleep(0.2)
                if not is_active:
                    raise RuntimeError("Test recording did not become active")
                summary["test_recording_active"] = True
                print(json.dumps(summary), flush=True)
                sys.stdin.readline()
            finally:
                if is_active:
                    stopped = request_obs("StopRecord")
                    for _ in range(50):
                        if not request_obs("GetRecordStatus").get("outputActive"):
                            break
                        time.sleep(0.2)
                    else:
                        raise RuntimeError("OBS test recording did not stop")
                    print(json.dumps({"recording_stopped": True, "outputPath": stopped.get("outputPath")}), flush=True)
        else:
            print(json.dumps(summary))


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        sys.exit(1)
