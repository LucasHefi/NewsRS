import { resolve } from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'visual-dist',
    emptyOutDir: true,
    rollupOptions: {
      input: resolve(import.meta.dirname, 'visual-output.html'),
      output: { entryFileNames: 'visual.js', assetFileNames: 'visual.css', codeSplitting: false },
    },
  },
})
