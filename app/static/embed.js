/* UniServe 独立站客服组件嵌入脚本。
   商家用法（接入中心一键复制）：
   <script src="https://你的服务地址/static/embed.js"
           data-uniserve-key="usk_live_..." async></script>
   页面右下角出现「在线客服」按钮，点开是买家对话窗（iframe 指向 /widget）。
   API Key 是店铺组件的公开标识（限流+可吊销），不是账号密码。 */
(function () {
  var script = document.currentScript;
  if (!script) return;
  var key = script.getAttribute("data-uniserve-key") || "";
  var origin = script.getAttribute("data-uniserve-origin") ||
    new URL(script.src).origin;
  if (!key) { console.warn("[UniServe] 缺少 data-uniserve-key，组件未加载"); return; }
  if (document.getElementById("uniserve-widget-btn")) return;

  var btn = document.createElement("button");
  btn.id = "uniserve-widget-btn";
  btn.type = "button";
  btn.textContent = "在线客服";
  btn.setAttribute("aria-label", "打开在线客服");
  btn.style.cssText = [
    "position:fixed", "right:20px", "bottom:20px", "z-index:2147483000",
    "height:44px", "padding:0 20px", "border:0", "border-radius:999px",
    "background:#175CD3", "color:#fff", "font:500 14px/1 -apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif",
    "box-shadow:0 4px 16px rgb(16 24 40 / .18)", "cursor:pointer"
  ].join(";");

  var frame = null;
  function toggle() {
    if (frame) {
      var open = frame.style.display !== "none";
      frame.style.display = open ? "none" : "block";
      btn.textContent = open ? "在线客服" : "关闭客服";
      return;
    }
    frame = document.createElement("iframe");
    frame.title = "在线客服";
    frame.src = origin + "/widget?embed=1&key=" + encodeURIComponent(key);
    frame.style.cssText = [
      "position:fixed", "right:20px", "bottom:76px", "z-index:2147483000",
      "width:min(400px,calc(100vw - 32px))", "height:min(600px,calc(100dvh - 110px))",
      "border:1px solid #E2E8F0", "border-radius:16px", "background:#fff",
      "box-shadow:0 12px 32px rgb(16 24 40 / .16)"
    ].join(";");
    document.body.appendChild(frame);
    btn.textContent = "关闭客服";
  }
  btn.addEventListener("click", toggle);
  document.body.appendChild(btn);
})();
