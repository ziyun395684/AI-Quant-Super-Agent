import { defineConfig } from 'vite';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  define: { __AQS_WORKSPACE__: 'true' },
  publicDir: false,
  build: {
    outDir: 'dist-workspace',
    rolldownOptions: { input: fileURLToPath(new URL('./workspace.html', import.meta.url)) },
  },
});
