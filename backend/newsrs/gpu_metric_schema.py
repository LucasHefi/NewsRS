"""Optional GPU index 0 measurements added to each OBS metric sample."""
STATEMENTS=(
    'ALTER TABLE obs_metric_samples ADD COLUMN gpu_percent REAL CHECK(gpu_percent IS NULL OR gpu_percent BETWEEN 0 AND 100)',
    'ALTER TABLE obs_metric_samples ADD COLUMN gpu_memory_percent REAL CHECK(gpu_memory_percent IS NULL OR gpu_memory_percent BETWEEN 0 AND 100)',
)
