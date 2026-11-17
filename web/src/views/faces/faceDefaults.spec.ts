import { describe, expect, it } from 'vitest';
import { FACE_PRESETS, blankFacePayload, facePreset } from './faceDefaults';

describe('face presets', () => {
  it('ALZ preset follows the on-site demo contract', () => {
    const preset = facePreset('alz');
    expect(preset.n_supports).toBe(221);
    expect(preset.step_m).toBe(1);
    expect(preset.tag).toBe('opcua');
    expect(preset.url).toBe('opc.tcp://192.168.54.22:60020');
    expect(preset.refresh_seconds).toBe(60);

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
    expect(payload.source.url).toBe('opc.tcp://192.168.54.22:60020');
  });

  it('40109 preset keeps the existing mock face shape', () => {
    const preset = facePreset('40109');
    expect(preset.n_supports).toBe(172);
    expect(preset.step_m).toBe(0.865);
    expect(preset.tag).toBe('mock');
    expect(preset.refresh_seconds).toBe(1);

    const payload = blankFacePayload({
      n_supports: preset.n_supports,
      step_m: preset.step_m,
      tag: preset.tag,
      url: preset.url,
      refresh_seconds: preset.refresh_seconds
    });
    expect(payload.source.index_end).toBe(172);
    expect(payload.support_spacing_m).toBe(preset.support_spacing_m);
    expect(payload.face_length_m).toBe(Number((172 * preset.support_spacing_m).toFixed(3)));
    expect(payload.source.refresh_seconds).toBe(1);
    expect(payload.source.tag).toBe('mock');
  });

  it('exposes both presets in a stable order', () => {
    expect(FACE_PRESETS.map((item) => item.key)).toEqual(['alz', '40109']);
  });
});
