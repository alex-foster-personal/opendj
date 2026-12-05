/**
 * Test entry: drawWaveRow bundled TOGETHER with the section painter's lazy
 * loader, so a test can await `loadSectionsApi()` on the same module instance
 * drawWaveRow reads. Issue #15369.
 */
export { drawWaveRow } from '../../../src/lib/components/rb/wave/render';
export { loadSectionsApi } from '../../../src/lib/components/rb/wave/sections-lazy.svelte';
