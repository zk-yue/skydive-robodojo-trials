import test from 'node:test';
import assert from 'node:assert/strict';
import { ClockComparison, formatDuration } from '../web/timing.js';

// 40 ms is one control cycle. Camera frames can cover multiple cycles.
function measure(stepMs, rate, count = 50) {
  const clock = new ClockComparison();
  let reading;
  for (let i = -1; i <= count; i++) {
    reading = clock.sample({seq: i + 10, simTime: 123 + i * stepMs / 1000, rtf: rate}, 3000 + i * 80);
  }
  return reading;
}

test('the two measured times agree despite an arbitrary episode starting time', () => {
  assert.deepEqual(measure(80, 1), {wall: 4000, sim: 4000, ratio: 1, delta: 0, state: 'synced'});
  assert.equal(measure(80, 1, 37).state, 'sampling');
  assert.equal(measure(80, null).state, 'sampling');
});

test('arrival intervals and the recent server speed must both agree', () => {
  assert.equal(measure(40, 1).state, 'offset');
  assert.equal(measure(40, 1).delta, -2000);
  assert.equal(measure(120, 1).ratio, 1.5);
  assert.equal(measure(80, .93).state, 'slow');
  assert.equal(measure(80, 1.06).state, 'fast');
});

test('ignore a cached frame, a clock rollback, a gap or a new connection', () => {
  const clock = new ClockComparison();
  const frame = (seq, simTime, t) => clock.sample({seq, simTime, rtf: 1}, t);
  assert.equal(frame(8, 2, 0), null);
  assert.equal(frame(9, 2.48, 15).wall, 0);
  assert.equal(frame(10, 2.56, 102).delta, -7);
  assert.equal(frame(11, 0, 123), null);
  assert.equal(frame(12, .08, 200).sim, 0);
  assert.equal(frame(13, 1, 800), null);
  assert.equal(frame(14, 1.08, 880).wall, 0);
  assert.equal(frame(1, 1.16, 960), null);
  assert.equal(frame(2, 1.24, 1040).sim, 0);
  clock.reset();
  assert.equal(frame(3, 1.32, 1120), null);
});

test('long sessions show elapsed hours and millisecond precision', () => {
  assert.equal(formatDuration(71), '00:00.071');
  assert.equal(formatDuration(59999), '00:59.999');
  assert.equal(formatDuration(3600001), '01:00:00.001');
});
