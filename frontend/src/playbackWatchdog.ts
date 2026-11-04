/** Detect a frozen media clock only while observations are timely and visible. */
export class PlaybackWatchdog {
  private time: number | null = null
  private progressAt = 0
  private sampledAt = 0

  sample(now: number, position: number, visible: boolean, playing: boolean): boolean {
    if (!Number.isFinite(now) || !Number.isFinite(position) || !visible || !playing) {
      this.time = null
      return false
    }
    // A suspended or heavily throttled tab is not evidence of a media stall.
    if (this.time === null || now < this.sampledAt || now - this.sampledAt > 12000 || Math.abs(position - this.time) >= 0.05) {
      this.time = position
      this.progressAt = now
      this.sampledAt = now
      return false
    }
    this.sampledAt = now
    return now - this.progressAt >= 20000
  }
}
