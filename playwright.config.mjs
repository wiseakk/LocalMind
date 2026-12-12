import path from 'node:path';
import { defineConfig } from '@playwright/test';

const output=process.env.LOCALMIND_QUALITY_OUTPUT;
export default defineConfig({
  testDir:'./tests/browser',
  // Keep the decorative scene suite available as an explicit component run.
  testIgnore:process.env.LOCALMIND_LEGACY_SCENE_TESTS==='1'?[]:['**/constellation.spec.mjs','**/canvas-performance.spec.mjs'],
  fullyParallel:false,workers:1,timeout:30000,
  use:{
    baseURL:process.env.LOCALMIND_TEST_URL || 'http://127.0.0.1:8765',
    viewport:{width:1440,height:1000},headless:true,
    trace:'retain-on-failure',screenshot:'only-on-failure',
  },
  reporter:output?[['list'],['json',{outputFile:path.join(output,'playwright.json')}]]:'list',
  outputDir:output?path.join(output,'browser-artifacts'):'test-results',
  snapshotPathTemplate:'{testDir}/visual-baseline/{arg}{ext}',
});
