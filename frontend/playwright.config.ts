import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir:'./tests',fullyParallel:false,workers:1,timeout:360_000,expect:{timeout:12_000},
  use:{
    baseURL:process.env.UNSTALL_UI_URL??'http://127.0.0.1:19005',
    viewport:{width:1440,height:950},actionTimeout:25_000,
    trace:'off',video:'off',screenshot:'off',
  },
})
