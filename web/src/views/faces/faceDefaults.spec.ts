import { describe, expect, it } from 'vitest';
import { FACE_PRESETS, blankFacePayload, facePreset, guessRecognizerId } from './faceDefaults';

describe('face presets', () => {
  it('40108 preset follows the on-site contract', () => {
    const preset = facePreset('alz');
    expect(preset.label).toContain('40108 现场');
    expect(preset.n_supports).toBe(221);
    expect(preset.step_m).toBe(1);
    expect(preset.tag).toBe('opcua');
    expect(preset.url).toBe('opc.tcp://192.168.54.22:60020');
    expect(preset.refresh_seconds).toBe(60);
    expect(preset.recognizer_id).toBe('40108-20261108');

    const payload = blankFacePayload({
      name: 'ALZ',
      n_supports: preset.n_supports,
      step_m: preset.step_m,
      tag: preset.tag,
      url: preset.url,
      refresh_seconds: preset.refresh_seconds
    });
    expect(payload.n_supports).toBe(221);
    expect(payload.step_m).toBe(1);
    expect(payload.source.index_end).toBe(221);
    expect(payload.support_spacing_m).toBe(preset.support_spacing_m);
    expect(payload.face_length_m).toBe(Number((221 * preset.support_spacing_m).toFixed(3)));
    expect(payload.source.refresh_seconds).toBe(60);
    expect(payload.source.time_step_seconds).toBe(0);
    expect(payload.source.demo_cut_seconds).toBe(0);
    expect(payload.source.url).toBe('opc.tcp://192.168.54.22:60020');
    expect(payload.source.minutes_keep_days).toBe(90);
    expect(payload.recognizer.threshold).toBeNull();
    expect(payload.recognizer.id).toBe('40108-20261108');
    expect('model' in payload.recognizer).toBe(false);
  });

  it('40086 preset is a 221-support mock using 40108 data', () => {
    const preset = facePreset('40086');
    expect(preset.n_supports).toBe(221);
    expect(preset.step_m).toBe(1);
    expect(preset.tag).toBe('mock');
    expect(preset.demo_cut_seconds).toBe(10);
    expect(preset.refresh_seconds).toBe(Number((10 / 6).toFixed(3)));
    expect(preset.recognizer_id).toBe('40086-20261108');

    const payload = blankFacePayload({
      n_supports: preset.n_supports,
      step_m: preset.step_m,
      tag: preset.tag,
      url: preset.url,
      demo_cut_seconds: preset.demo_cut_seconds,
      recognizer_id: preset.recognizer_id
    });
    expect(payload.source.index_end).toBe(221);
    expect(payload.face_length_m).toBe(Number((221 * preset.support_spacing_m).toFixed(3)));
    expect(payload.source.demo_cut_seconds).toBe(10);
    expect(payload.source.refresh_seconds).toBe(preset.refresh_seconds);
    expect(payload.source.time_step_seconds).toBe(0);
    expect(payload.recognizer.id).toBe('40086-20261108');
    expect(payload.recognizer.maintenance_start_hour).toBe(0);
    expect(payload.recognizer.maintenance_end_hour).toBe(0);
  });

  it('40109 preset keeps the existing mock face shape', () => {
    const preset = facePreset('40109');
    expect(preset.n_supports).toBe(172);
    expect(preset.step_m).toBe(0.865);
    expect(preset.tag).toBe('mock');
    expect(preset.demo_cut_seconds).toBe(30);
    expect(preset.refresh_seconds).toBe(5);
    expect(preset.recognizer_id).toBe('40109-20261108');

    const payload = blankFacePayload({
      n_supports: preset.n_supports,
      step_m: preset.step_m,
      tag: preset.tag,
      url: preset.url,
      demo_cut_seconds: preset.demo_cut_seconds,
      recognizer_id: preset.recognizer_id
    });
    expect(payload.source.index_end).toBe(172);
    expect(payload.support_spacing_m).toBe(preset.support_spacing_m);
    expect(payload.face_length_m).toBe(Number((172 * preset.support_spacing_m).toFixed(3)));
    // 演示出刀间隔 30 秒 → 采集周期 5 秒；业务时钟由后端推算，模拟步进置 0
    expect(payload.source.demo_cut_seconds).toBe(30);
    expect(payload.source.refresh_seconds).toBe(5);
    expect(payload.recognizer.id).toBe('40109-20261108');
    expect(payload.source.tag).toBe('mock');
    expect(payload.source.time_step_seconds).toBe(0);
    expect(payload.recognizer.threshold).toBeNull();
    expect(payload.recognizer.maintenance_start_hour).toBe(0);
    expect(payload.recognizer.maintenance_end_hour).toBe(0);
  });

  it('40180 preset accelerates the calibration acceptance run', () => {
    const preset = facePreset('40180');
    expect(preset.n_supports).toBe(221);
    expect(preset.step_m).toBe(1);
    expect(preset.tag).toBe('mock');
    expect(preset.url).toBe('opc.tcp://127.0.0.1:40180');
    expect(preset.demo_cut_seconds).toBe(5);
    expect(preset.demo_interval_seconds).toBe(3600);
    expect(preset.refresh_seconds).toBe(Number((5 / 6).toFixed(3)));
    expect(preset.recognizer_id).toBe('40180-20261121');

    const payload = blankFacePayload({
      n_supports: preset.n_supports,
      step_m: preset.step_m,
      tag: preset.tag,
      url: preset.url,
      demo_cut_seconds: preset.demo_cut_seconds,
      demo_interval_seconds: preset.demo_interval_seconds,
      recognizer_id: preset.recognizer_id
    });
    expect(payload.source.demo_cut_seconds).toBe(5);
    expect(payload.source.demo_interval_seconds).toBe(3600);
    expect(payload.source.refresh_seconds).toBe(preset.refresh_seconds);
    expect(payload.recognizer.id).toBe('40180-20261121');
    expect(payload.recognizer.maintenance_start_hour).toBe(0);
    expect(payload.recognizer.maintenance_end_hour).toBe(0);
  });

  it('never puts a demo cut interval on a field face', () => {
    const payload = blankFacePayload({ tag: 'opcua', demo_cut_seconds: 30 });
    expect(payload.source.demo_cut_seconds).toBe(0);
    expect(payload.source.refresh_seconds).toBe(60);
  });

  it('exposes all presets in a stable order', () => {
    expect(FACE_PRESETS.map((item) => item.key)).toEqual(['alz', '40086', '40109', '40180']);
  });
});

describe('guessRecognizerId', () => {
  const ids = ['40109-20261108', '40108-20261108', '40086-20261108', '40086-20270115'];
  it('matches the face number in the name, newest date first', () => {
    expect(guessRecognizerId('40109 工作面', ids)).toBe('40109-20261108');
    expect(guessRecognizerId('ALZ 40108 工作面', ids)).toBe('40108-20261108');
    expect(guessRecognizerId('ALZ 40086 工作面', ids)).toBe('40086-20270115');
  });
  it('returns null when nothing matches or name is empty', () => {
    expect(guessRecognizerId('东翼 1203', ids)).toBeNull();
    expect(guessRecognizerId('  ', ids)).toBeNull();
  });
});
