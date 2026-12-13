import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.hw2crew.companion',
  appName: 'HW-2 Crew Companion',
  webDir: 'dist',
  server: {
    // Use an HTTP app origin so Android can reach the laptop's HTTP API on LAN.
    androidScheme: 'http',
  },
};

export default config;
