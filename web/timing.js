// Pair both clocks at frame boundaries. The Mac clock is independent of the
// server's rate estimate, and includes any change in delivery latency.
export class ClockComparison {
  reset() {
    this.previous = null;
    this.start = null;
  }

  sample({seq, simTime, rtf}, receivedAt) {
    if (!Number.isFinite(simTime) || simTime < 0 || !Number.isInteger(seq)) {
      this.reset();
      return null;
    }
    const frame = {seq, wall: receivedAt, sim: Math.round(simTime * 1000)};
    const prev = this.previous;
    this.previous = frame;
    // A new connection can first receive the cached image from before a pause.
    if (!prev || seq <= prev.seq || frame.sim < prev.sim ||
        frame.wall < prev.wall || frame.wall - prev.wall >= 600) {
      this.start = null;
      return null;
    }
    this.start ??= frame;
    const wall = Math.round(frame.wall - this.start.wall);
    const sim = frame.sim - this.start.sim;
    const delta = sim - wall;
    const ratio = wall >= 3000 ? sim / wall : null;
    let state = 'sampling';
    if (ratio !== null && Number.isFinite(rtf) && rtf >= 0) {
      if (rtf < .98) state = 'slow';
      else if (rtf > 1.02) state = 'fast';
      else if (Math.abs(delta) > Math.min(100, wall * .01)) state = 'offset';
      else state = 'synced';
    }
    return {wall, sim, delta, ratio, state};
  }
}

export function formatDuration(ms) {
  const seconds = Math.floor(ms / 1000);
  const hours = Math.floor(seconds / 3600);
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60];
  if (hours) parts.unshift(hours);
  return parts.map(n => String(n).padStart(2, '0')).join(':') + '.' + String(ms % 1000).padStart(3, '0');
}
