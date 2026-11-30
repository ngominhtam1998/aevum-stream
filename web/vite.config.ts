import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Relative base so the static bundle works on both root domains and GitHub Pages subpaths
  base: "./",
});
