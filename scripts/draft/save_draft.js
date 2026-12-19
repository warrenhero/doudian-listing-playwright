// 保存草稿 + 直接取草稿 ID（0.3.12）
// 用法：browser_run_code_unsafe { filename: "scripts/draft/save_draft.js" }
// 返回：{ ok, draft_id, id_source, save_api, modal, api_failed, clicks, url }
//   id_source = save_api | url | none
//   none 时回退到草稿箱按最新一条取 ID（见 browser-draft.md「保存时」）
// 0.3.12 两处改动（第九轮实测）：
//   1. 保存接口可能 errno:0 但 msg 是失败原因（如「白底图比例要求1:1」），按失败处理。
//   2. 点击被残留遮罩挡住时既无请求也无弹窗：先清场（关 AI 素材抽屉、遮罩放行、隐藏空 modal-root）再点一次。
async (page) => {
  const posts = [];
  const isSavePath = (path) => /addWithSchema|editWithSchema/.test(path);
  const onResp = async (r) => {
    try {
      const req = r.request();
      if (req.method() !== 'POST') return;
      const u = req.url();
      if (!/jinritemai\.com/.test(u)) return;
      if (!/(tproduct|product|draft|publish|save)/i.test(u)) return;
      const ct = r.headers()['content-type'] || '';
      if (!/json/i.test(ct)) return;
      const t = await r.text();
      if (!t) return;
      let j = null;
      try { j = JSON.parse(t); } catch (e) {}
      const raw = j && j.errno !== undefined ? j.errno : (j ? j.code : null);
      // 接口可能把 errno 返回成字符串 "0"；统一转数字再比较，避免把成功误判为失败。
      const errno = raw === undefined || raw === null || raw === ''
        ? null : (Number.isFinite(Number(raw)) ? Number(raw) : raw);
      const m = t.match(/"product_?[iI]d"\s*:\s*"?(\d{15,20})"?/) || t.match(/"draft_?[iI]d"\s*:\s*"?(\d{15,20})"?/);
      posts.push({
        path: u.split('?')[0].replace(/^https?:\/\/[^/]+/, ''),
        status: r.status(),
        errno,
        msg: (j && j.msg) || '',
        id: m ? m[1] : null,
      });
    } catch (e) {}
  };
  // 记录是否真的发出了保存请求：响应超时/非 JSON 时 posts 为空，不能据此再点一次「保存草稿」。
  const saveRequests = [];
  const onReq = (req) => {
    try {
      if (req.method() !== 'POST') return;
      const u = req.url();
      if (!/jinritemai\.com/.test(u)) return;
      if (!/(tproduct|product|draft|publish|save)/i.test(u)) return;
      saveRequests.push(u.split('?')[0]);
    } catch (e) {}
  };
  page.on('response', onResp);
  page.on('request', onReq);

  const clearOverlays = () => page.evaluate(() => {
    const close = document.querySelector('button[aria-label="关闭AI素材工具"]');
    if (close && close.offsetParent !== null) close.click();
    document.querySelectorAll('.ecom-g-modal-mask, .ecom-g-drawer-mask')
      .forEach((m) => { m.style.pointerEvents = 'none'; });
    [...document.querySelectorAll('.ecom-g-modal-root')].forEach((r) => {
      if (r.getBoundingClientRect().width > 0 && !r.querySelector('.ecom-g-modal:not([class*="leave"])')) {
        r.style.display = 'none';
      }
    });
  });

  const clickSave = async () => {
    const btn = page.locator('button, div[role=button], span').filter({ hasText: /^保存草稿$/ }).last();
    await btn.scrollIntoViewIfNeeded().catch(() => {});
    const box = await btn.boundingBox();
    if (!box) throw new Error('找不到「保存草稿」按钮，本次未点击（不要重复调用，先查遮罩/页签）');
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  };

  let modal = '';
  let apiFailed = null;
  let clicks = 0;
  const deadline = Date.now() + 70000;
  try {
    await clickSave();
    clicks += 1;
    let lastActivity = Date.now();

    while (Date.now() < deadline) {
      await page.waitForTimeout(1000);
      const m = page.locator('.ecom-g-modal-root, .ecom-g-modal').filter({ hasText: /保存成功|保存失败|请完善|商品已删除/ }).last();
      if (await m.count()) {
        modal = (await m.innerText().catch(() => '')).replace(/\s+/g, ' ').slice(0, 300);
        break;
      }
      const saves = posts.filter((p) => isSavePath(p.path));
      const bad = saves.find((p) => (p.errno !== null && p.errno !== 0)
        || (p.msg && /要求|失败|不符合|请|不能/.test(p.msg)));
      if (bad) { apiFailed = bad; break; }
      if (saves.length) lastActivity = Date.now();
      // 10 秒内既没有发出保存请求也没有结果弹窗 = 点击被遮罩吃掉：清场后重试一次。
      // 已发出请求（哪怕响应超时/非 JSON）绝不补点，避免重复保存。
      if (!saveRequests.length && !saves.length && clicks < 2 && Date.now() - lastActivity > 10000) {
        await clearOverlays();
        await page.waitForTimeout(500);
        await clickSave();
        clicks += 1;
        lastActivity = Date.now();
      }
    }
    const okBtn = page.getByText('我知道了', { exact: true }).last();
    if (await okBtn.count()) { await okBtn.click({ force: true }).catch(() => {}); }
    await page.waitForTimeout(1500);
  } finally {
    page.off('response', onResp);
    page.off('request', onReq);
  }

  const urlId = (page.url().match(/[?&]product_id=(\d{15,20})/) || [])[1] || null;
  const apiOk = posts.filter((p) => isSavePath(p.path) && p.id && (!p.errno || p.errno === 0)).pop();
  const draft_id = (apiOk && apiOk.id) || urlId || null;
  return {
    ok: !apiFailed && !!draft_id,
    draft_id,
    id_source: apiOk ? 'save_api' : (urlId ? 'url' : 'none'),
    save_api: posts.slice(-6),
    modal,
    api_failed: apiFailed,
    clicks,
    url: page.url(),
  };
}
