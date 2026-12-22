// The phone app's screen: the desktop app's own eye and status board, built into the APK's assets
// (apps/iris-phone runs this). `npx vite build -c vite.phone.config.ts`
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: "../iris-phone/app/build/ui",
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
    rollupOptions: { input: "phone.html" },
  },
});
