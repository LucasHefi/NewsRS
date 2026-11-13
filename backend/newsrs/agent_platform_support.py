"""Platform limits for selected agent operations, not a dependency probe."""
import sys
from typing import Literal
from pydantic import BaseModel, ConfigDict, model_validator

Support = Literal['implemented', 'unsupported', 'unknown']

class PlatformSupport(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    platform: Literal['linux', 'windows', 'other']
    backup_create: Support
    backup_read_bytes: Support
    backup_verify: Support
    backup_restore: Support
    backup_leftovers: Support
    backup_cleanup: Support
    backup_upload: Support
    work_link_cleanup: Support
    orphan_results_audio: Support
    visual_import: Support
    visual_delete: Support
    dataset_selection_change: Support
    text_plugin_registry: Support
    visual_bridge_control: Support
    permissions_verified: Literal[False] = False
    dependencies_verified: Literal[False] = False

    @model_validator(mode='after')
    def consistent_platform(self):
        expected_backup = 'implemented' if self.platform == 'linux' else 'unsupported'
        expected_visual = 'implemented' if self.platform == 'linux' else 'unsupported' if self.platform == 'windows' else 'unknown'
        if any(getattr(self, field) != expected_backup for field in ('backup_create', 'backup_read_bytes', 'backup_verify', 'backup_restore', 'backup_leftovers', 'backup_cleanup', 'backup_upload', 'work_link_cleanup', 'orphan_results_audio', 'dataset_selection_change', 'text_plugin_registry', 'visual_bridge_control')) or self.visual_import != expected_visual or self.visual_delete != expected_visual:
            raise ValueError('Platform support conflicts with known implementation limits')
        return self


def platform_support(platform: str | None = None) -> PlatformSupport:
    platform = sys.platform if platform is None else platform
    system = 'linux' if platform.startswith('linux') else 'windows' if platform == 'win32' else 'other'
    backup = 'implemented' if system == 'linux' else 'unsupported'
    visual = 'implemented' if system == 'linux' else 'unsupported' if system == 'windows' else 'unknown'
    return PlatformSupport(platform=system, backup_create=backup, backup_read_bytes=backup,
                           backup_verify=backup, backup_restore=backup, backup_leftovers=backup, backup_cleanup=backup, backup_upload=backup,
                           work_link_cleanup=backup, orphan_results_audio=backup,
                           visual_import=visual, visual_delete=visual,
                           dataset_selection_change=backup, text_plugin_registry=backup, visual_bridge_control=backup)
