"""Internal live-effect interface backed by a trusted Windows VST3 process.

This does not accept network configuration or establish plugin isolation. It
is not attached to the public bridge or its user interface.
"""
from pathlib import Path
import sys
import threading

# The live bridge also loads its sibling modules as standalone scripts.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_live_vst3 import LiveEffectError
from newsrs.vst3_live_pcm import Vst3LivePCM
from newsrs.windows_vst3_process import WindowsVst3Process


class WindowsLiveEffect:
    """Present begin/process/end to the live bridge without exposing a socket."""
    def __init__(self, host, plugin, class_id, *, parameters=None, plugin_bundle=None, _pcm_factory=Vst3LivePCM):
        self._host, self._plugin, self._class_id = host, plugin, class_id
        self._parameters, self._bundle, self._pcm_factory = parameters, plugin_bundle, _pcm_factory
        self._lock = threading.RLock(); self._effect = None; self._failed = False
        self.active = False; self.latency_frames = None; self.clipped_samples = 0

    def begin(self):
        with self._lock:
            if self.active or self._failed: raise LiveEffectError('Efekt není možné připravit.')
            def process_factory(host, plugin, class_id, **kwargs):
                return WindowsVst3Process(host, plugin, class_id, plugin_bundle=self._bundle, **kwargs)
            try:
                self._effect = self._pcm_factory(self._host, self._plugin, self._class_id,
                    parameters=self._parameters, _effect_factory=process_factory)
                self.latency_frames = self._effect.latency_frames
                self.clipped_samples = 0; self.active = True
            except Exception:
                self._failed = True
                if self._effect is not None:
                    try: self._effect.close(graceful=False)
                    except Exception: pass
                    self._effect = None
                raise LiveEffectError('Efekt se nepodařilo připravit.') from None

    def process(self, pcm):
        with self._lock:
            if not self.active or self._failed: raise LiveEffectError('Efekt není aktivní.')
            try:
                result = self._effect.process(pcm)
                self.clipped_samples = self._effect.clipped_samples
                return result
            except Exception:
                self._failed = True; self.active = False
                # Even validation or adapter errors that occur before the PCM
                # layer aborts its child must release the effect session. The
                # process wrapper retains verified inputs if termination cannot
                # be confirmed; never turn this failure into a reusable session.
                try:
                    self.end()
                except LiveEffectError:
                    pass
                raise LiveEffectError('Efekt nedokončil zvukový blok.') from None

    def end(self):
        with self._lock:
            effect, self._effect = self._effect, None
            self.active = False
            if effect is None: return
            try:
                effect.close(graceful=not self._failed)
                if effect.effect.termination_confirmed is not True:
                    raise LiveEffectError('Ukončení efektu nelze potvrdit.')
            except Exception:
                self._failed = True
                raise LiveEffectError('Efekt se nepodařilo bezpečně ukončit.') from None

    def abort(self):
        with self._lock:
            self._failed = True
            try: self.end()
            except LiveEffectError: pass
