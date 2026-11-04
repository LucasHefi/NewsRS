"""Persistent thresholds for the locally monitored disk and NVIDIA temperature."""

DEFAULTS = {'revision': 0, 'disk_warning_mib': 1024, 'disk_critical_mib': 256,
            'gpu_warning_c': 85, 'gpu_critical_c': 95}

STATEMENT = '''CREATE TABLE alert_thresholds (
    id INTEGER NOT NULL PRIMARY KEY CHECK (id=1),
    revision INTEGER NOT NULL CHECK (typeof(revision)='integer' AND revision BETWEEN 1 AND 2147483647),
    disk_warning_mib INTEGER NOT NULL CHECK (typeof(disk_warning_mib)='integer' AND disk_warning_mib BETWEEN 2 AND 1048576),
    disk_critical_mib INTEGER NOT NULL CHECK (typeof(disk_critical_mib)='integer' AND disk_critical_mib BETWEEN 1 AND 1048575),
    gpu_warning_c INTEGER NOT NULL CHECK (typeof(gpu_warning_c)='integer' AND gpu_warning_c BETWEEN 30 AND 119),
    gpu_critical_c INTEGER NOT NULL CHECK (typeof(gpu_critical_c)='integer' AND gpu_critical_c BETWEEN 31 AND 120),
    CHECK (disk_critical_mib < disk_warning_mib),
    CHECK (gpu_warning_c < gpu_critical_c)
)'''
