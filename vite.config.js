import fs from "node:fs";
import { fileURLToPath } from "node:url";

// public/data/size-charts 의 파일 이름 목록을 'virtual:size-charts' 로 넣어 준다 (src/pages/brand.js 가 읽는다).
// 사이트는 서버 없이 파일만 올리므로 어떤 사이즈표가 있는지 알 방법이 없어, 빌드할 때 목록을 만들어 둔다.
// 배포는 푸시할 때마다 새로 빌드하므로 사이즈표 파일을 넣고 푸시하면 목록도 함께 바뀐다
function sizeCharts() {
  const virtualId = "virtual:size-charts";
  const resolvedId = "\0" + virtualId;
  const dir = fileURLToPath(new URL("./public/data/size-charts", import.meta.url));
  return {
    name: "size-charts",
    resolveId(id) {
      if (id === virtualId) return resolvedId;
    },
    load(id) {
      if (id !== resolvedId) return;
      const files = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => !f.startsWith(".")).sort() : [];
      return `export default ${JSON.stringify(files)}`;
    },
    // 개발 서버를 켜 둔 채 사이즈표를 넣고 빼면, 다음에 화면을 열 때 목록을 다시 읽는다
    configureServer(server) {
      server.watcher.on("all", (event, file) => {
        if ((event !== "add" && event !== "unlink") || !file.startsWith(dir)) return;
        const mod = server.moduleGraph.getModuleById(resolvedId);
        if (mod) server.moduleGraph.invalidateModule(mod);
      });
    },
  };
}

export default {
  base: "/",
  plugins: [sizeCharts()],
};
