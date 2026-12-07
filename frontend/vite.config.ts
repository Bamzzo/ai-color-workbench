import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv, searchForWorkspaceRoot } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const apiTarget = env.VITE_API_PROXY ?? "http://127.0.0.1:8765";
  const shaderEnv = loadEnv(mode, fileURLToPath(new URL("..", import.meta.url)), "AI_SHADER_");
  const shaderSeconds = Number(shaderEnv.AI_SHADER_TIMEOUT_S);
  const apiTimeout = shaderSeconds > 180 && shaderSeconds <= 600
    ? Math.ceil((shaderSeconds + 20) * 1000) : 200_000;

  return {
    server: {
      port: 5173,
      fs: { allow: [searchForWorkspaceRoot(process.cwd()), fileURLToPath(new URL("../shaders", import.meta.url))] },
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: true,
          timeout: apiTimeout,
          proxyTimeout: apiTimeout,
        },
        "/ws": {
          target: apiTarget,
          ws: true,
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: "dist",
      sourcemap: true,
    },
  };
});
