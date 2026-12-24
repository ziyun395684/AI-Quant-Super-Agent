import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  publicDir: false,
  build: {
    outDir: 'dist-workspace',
    rolldownOptions: { input: fileURLToPath(new URL('./workspace.html', import.meta.url)) },
  },
});
