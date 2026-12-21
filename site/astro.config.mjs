import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://michaelvincent34.github.io",
  compressHTML: false,
  build: { format: "file" },
});
