"""Inventory dependencies inside the local NewsRS bundles using disposable extraction."""
import json
import os
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

APP = "io.github.LucasHefi.NewsRS"


def run(*args, env=None):
    return subprocess.run(args, env=env, capture_output=True, text=True, check=True, timeout=90).stdout.strip()


def inventory(python_root: Path, docs: Path, repository: Path):
    components = []
    for folder in sorted(python_root.glob("*.dist-info")):
        metadata = BytesParser().parsebytes((folder / "METADATA").read_bytes())
        classifiers = metadata.get_all("Classifier", [])
        components.append({
            "distribution": metadata["Name"],
            "version": metadata["Version"],
            "requires": metadata.get_all("Requires-Dist", []),
            "license_expression": metadata.get("License-Expression"),
            "license_classifiers": [item for item in classifiers if item.startswith("License ::")],
            "declared_license_files": metadata.get_all("License-File", []),
            "packaged_license_files": {
                str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
                for p in sorted(folder.rglob("*"))
                if p.is_file() and ("licenses" in p.relative_to(folder).parts or p.name.lower().startswith(("license", "copying", "notice")))
            },
        })
    lock = json.loads((docs / "frontend-package-lock.json").read_text())["packages"]
    licenses = {}
    for name in ["react", "react-dom", "scheduler", "lucide-react"]:
        entry = lock[f"node_modules/{name}"]
        path = docs / "frontend-licenses" / f"{name}-{entry['version']}.txt"
        licenses[name] = {"version": entry["version"], "license_from_lock": entry.get("license"),
                          "license_sha256": sha256(path.read_bytes()).hexdigest()}
    for name in ("LICENSE", "NOTICE"):
        if (docs / name).read_bytes() != (repository / name).read_bytes():
            raise ValueError(f"License evidence differs in {docs}")
    return {"python": components, "frontend": licenses,
            "newsrs_license_sha256": sha256((docs / "LICENSE").read_bytes()).hexdigest(),
            "newsrs_notice_sha256": sha256((docs / "NOTICE").read_bytes()).hexdigest(),
            "python_lock_sha256": sha256((docs / "python-requirements.lock.txt").read_bytes()).hexdigest(),
            "frontend_lock_sha256": sha256((docs / "frontend-package-lock.json").read_bytes()).hexdigest()}


def payload_candidates(root: Path):
    suffixes = {".gguf", ".safetensors", ".pt", ".pth", ".wav", ".mp3", ".ogg", ".flac", ".vst", ".vst3", ".dll"}
    return [str(path.relative_to(root)) for path in sorted(root.rglob("*")) if path.suffix.lower() in suffixes]


def main():
    deb, bundle = (Path(path).resolve(strict=True) for path in sys.argv[1:])
    repository = Path.cwd()
    with TemporaryDirectory(prefix="newsrs-inventory-") as tmp:
        root = Path(tmp)
        deb_root = root / "deb"
        run("dpkg-deb", "--extract", str(deb), str(deb_root))
        folders = {}
        for name in ("home", "data", "config", "cache", "runtime", "installation"):
            folders[name] = root / name
            folders[name].mkdir(mode=0o700)
        env = {"HOME": str(folders["home"]), "XDG_DATA_HOME": str(folders["data"]),
               "XDG_CONFIG_HOME": str(folders["config"]), "XDG_CACHE_HOME": str(folders["cache"]),
               "XDG_RUNTIME_DIR": str(folders["runtime"]), "FLATPAK_USER_DIR": str(folders["installation"]),
               "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent", "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
        run("flatpak", "install", "--user", "--bundle", "--noninteractive", "--no-deps", "--no-related", "-y", str(bundle), env=env)
        flatpak_root = Path(run("flatpak", "info", "--user", "--show-location", APP, "prototype", env=env)).resolve() / "files"
        if not flatpak_root.is_relative_to(folders["installation"]):
            raise ValueError("Unexpected Flatpak location")
        deb_components = inventory(deb_root / "usr/lib/newsrs-prototype/python", deb_root / "usr/share/doc/newsrs-prototype", repository)
        flatpak_components = inventory(flatpak_root / "lib/newsrs/python", flatpak_root / "share/doc/newsrs-prototype", repository)
        if deb_components != flatpak_components or not deb_components["python"]:
            raise ValueError("Bundled dependency inventories differ")
        fields = dict(shas={"deb": sha256(deb.read_bytes()).hexdigest(), "flatpak": sha256(bundle.read_bytes()).hexdigest()},
                      deb_version=run("dpkg-deb", "-f", str(deb), "Version"),
                      deb_runtime_dependencies=run("dpkg-deb", "-f", str(deb), "Depends"),
                      flatpak_commit=run("flatpak", "info", "--user", "--show-commit", APP, "prototype", env=env),
                      flatpak_runtime=run("flatpak", "info", "--user", "--show-runtime", APP, "prototype", env=env),
                      packaged_dependencies=deb_components,
                      external_payload_candidates={"deb": payload_candidates(deb_root), "flatpak": payload_candidates(flatpak_root)})
        print(json.dumps(fields, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
