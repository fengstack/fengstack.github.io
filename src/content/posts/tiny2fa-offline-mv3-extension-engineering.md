---
title: "自己动手写一个轻量 MV3 2FA 扩展：从跨设备同步痛点到自动上架"
description: "记录一次动手写 Tiny2FA Authenticator（Edge / Chrome / Firefox MV3）的完整过程：因为常用 Chrome 和 Edge、换电脑又需要同步，而现有扩展要么年久失修要么过于臃肿，干脆自己用原生 Web Crypto（PBKDF2 + AES-256-GCM）、storage.sync、三层隔离、12 项 E2E 测试和 Edge Publish API v1.1 搭一个轻量干净的轮子。"
publishDate: 2026-12-17
updatedDate: 2026-12-18
tags: ["浏览器扩展", "MV3", "Web Crypto", "Playwright", "CI/CD"]
readTime: "约 12 分钟"
refLink:
  text: "项目官网：Tiny2FA Authenticator"
  url: "https://yunitytech.top/tiny2FA/"
---

现在用各类开发平台、云服务、GitHub、邮箱，基本全都要开 2FA。平时电脑前用 Chrome 和 Edge 的时间最多，每次登录都要专门摸手机看一眼验证码实在麻烦；可真要用浏览器扩展，去商店翻了一圈现有方案，结果都不太顺手：

* 要么很久没维护了，代码还停在旧架构、MV2 迁移补丁一堆；
* 要么体积臃肿、功能塞得太满，还顺手接了各种第三方网盘 OAuth，平白多申请了一堆域名读写权限。

而我自己的诉求其实很简单：**日常打开浏览器就能拿码，最好能跟着 Chrome / Edge 账号走，换台电脑登录同一套账号数据还在；平时不用外网请求、体积轻量，密码存在本地放心。**

既然现成的要么老、要么重，干脆基于原开源 Authenticator 的协议思路自己动手写一个——**Tiny2FA**（现已正式上架 [Microsoft Edge Add-ons 商店](https://microsoftedge.microsoft.com/addons/detail/tiny2fa-authenticator/jpcokajaijlillgnidchnfgmacailjem)，并上线了[项目官网](https://yunitytech.top/tiny2FA/)）。这篇文章就按折腾顺序记录一下从技术选型、安全边界、UI 打磨到自动化测试、上架 Edge 商店的整套过程。

---

## 一、 先定清楚三条底线：轻量、离线、可换机同步

动手之前先把“不做清单”定好，省得写着写着又做重了：

1. **零外部请求**：不连自己的后端，不接任何统计和第三方云盘（Google Drive / Dropbox / OneDrive 全砍掉），Manifest 里不申请 `host_permissions`。
2. **零重型加密依赖**：去掉 `crypto-js` 和任何需要 `unsafe-eval` / `wasm-unsafe-eval` 的模块，加解密和哈希全部走浏览器内置的 **Web Crypto API**。
3. **支持换电脑自动同步**：不接第三方云盘怎么同步？直接用浏览器原生的 `chrome.storage.sync`。平时主要用 Edge 或 Chrome，只要在同一账户下开启扩展同步，换台电脑重新登录浏览器就能把数据带过去；习惯纯单机存储的用户也可以在设置里一键切回 `local`。

技术栈选了 **WXT + React 19 + TypeScript Strict + Tailwind CSS v4 + Zustand + Valibot**。用 WXT 主要是图它一份代码可以直接打出 Edge、Chrome、Firefox MV3 三个包，开发期也有 HMR，还顺带解决了发布流程。

---

## 二、 代码怎么分：把纯逻辑彻底从 `chrome.*` API 剥出来

写浏览器扩展最容易踩的坑，就是组件里直接写 `chrome.storage`，算法里顺手调 `window`，后台脚本里挂几个全局变量完事。这么写前期快，后面只要想写单元测试，不是跑不起来就是满屏 Mock。

Tiny2FA 强制切成了三层：

```text
src/entrypoints/ & src/ui/   React 界面与 SW 入口（不做密码学计算，不直接拼存储结构）
            │
            ▼  仅通过 messages.ts / storage.ts 调用
src/platform/                chrome.storage (local/sync/session)、标签页注入、消息收口
            │
            ▼  单向依赖
src/core/                    纯 TypeScript 域逻辑（OTP 算法、Web Crypto、迁移解析、域名匹配）
                             禁止出现 chrome / browser / window / document
```

这么拆完之后效果非常直接：

* `src/core/` 只依赖标准 Web API（`crypto.subtle`、`TextEncoder`、`URL`、`Uint8Array`）。TOTP/HOTP（RFC 4226 / 6238）、Steam/Battle.net 特殊变体、Google Authenticator 导出的 `otpauth-migration://` Protobuf 解析，在本地跑 `vitest` 几百毫秒就出结果。
* **MV3 Service Worker 无状态化**：MV3 下 `background.js` 闲置几十秒就会被浏览器杀掉，绝不能靠模块全局变量记密码状态。解锁后的派生密钥直接放进内存级的 `chrome.storage.session`（不落硬盘、关浏览器即销毁），配合 `chrome.alarms` 做定时自动锁库。
* **消息来源校验**：`src/platform/messages.ts` 用判别联合收敛了所有扩展内通信消息。后台收到 `cacheSessionKey`、`lock`、`resetAutolock` 这类敏感操作时，会校验 `sender.id === chrome.runtime.id` 且 `!sender.tab`，防止注入进普通网页的脚本越权发消息。

---

## 三、 本地加密与换电脑同步的取舍

既然密钥可能通过 `chrome.storage.sync` 同步到浏览器厂商账号下，落盘前本地加密就不能含糊。

Tiny2FA 在开启主密码后，采用两步原生 Web Crypto 流程：

```typescript
export const PBKDF2_ITERATIONS = 600_000;

export async function deriveVaultSessionKey(
  password: string,
  saltBase64: string,
  keyId: string,
  iterations = PBKDF2_ITERATIONS,
): Promise<VaultSessionKey> {
  if (!password) {
    throw new Error("Password cannot be empty");
  }
  const salt = base64ToBytes(saltBase64);
  const passwordKey = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(password) as BufferSource,
    "PBKDF2",
    false,
    ["deriveBits"],
  );

  const derivedBits = await crypto.subtle.deriveBits(
    {
      name: "PBKDF2",
      salt: salt as BufferSource,
      iterations,
      hash: "SHA-256",
    },
    passwordKey,
    256,
  );

  return {
    keyId,
    rawKeyBase64: bytesToBase64(new Uint8Array(derivedBits)),
  };
}
```

每条账号的加密载荷都会重新生成随机的 12 字节 IV，走 **AES-256-GCM** 加密。这里我还加了一条死规则——**Fail-Closed**：只要库配置过主密码，但当前处于锁定状态或没拿到有效 Session Key，任何导入、新增或覆盖写入都直接拒掉并报错，绝不允许回退成明文写回存储。

至于跨电脑同步，在测试 Edge / Chrome 同步行为时需要注意一件事：`chrome.storage.sync` 单条 item 有字节限制（Chrome / Edge 通常为 8KB / item、总配额约 100KB），所以不能把整个大 JSON 盲目塞进单个 Key，拆分与校验必须跟着走，并且当单账号记录在 `local` 和 `sync` 之间迁移时，要保证新位置写入校验完成后再切换状态指针，避免断电或配额超限丢数据。

---

## 四、 写顺手后容易忽视的安全与交互坑

### 1. 域名匹配的“假一致”绕过

弹窗打开时，扩展会根据当前标签页 URL 把匹配的账号顶置并高亮。早期代码里判断域名规则如果简单用 `hostname.includes(rule)`，就会出现 `evil-github.com` 也能匹配 `github.com` 的问题。

`src/core/domain.ts` 改成了严格的边界匹配：

```typescript
export function hostMatchesRule(siteHost: string, ruleHost: string): boolean {
  const normalizedSite = siteHost.trim().toLowerCase();
  const normalizedRule = ruleHost.trim().toLowerCase().replace(/^\.+/, "");
  if (!normalizedSite || !normalizedRule) {
    return false;
  }
  return (
    normalizedSite === normalizedRule ||
    normalizedSite.endsWith(`.${normalizedRule}`)
  );
}
```

只有精确相等，或者带 `.` 前缀的真实子域名才放行。

### 2. 网页扫码与自动填充：按需注入，不留痕迹

既然不申请全站权限，点击“网页扫码”或“自动填充”时，全靠 `activeTab` + `chrome.scripting.executeScript` 在当次触发后把采集脚本注进当前页面。几个实际修过的小坑：

* **别直接覆盖 `window.onkeydown`**：覆盖宿主页面的全局事件处理会破坏原网站快捷键，改成独立的 `addEventListener`，用户按 `Esc` 取消框选或扫完码后把监听器和遮罩 DOM 一并移除。
* **防重入**：快速连点两次扫码按钮，不能给页面叠两层全屏框选蒙版。
* **绝不读写宿主页存储**：所有临时截图框坐标与通知全部走 `chrome.runtime` 消息通道，不碰原页面的 `localStorage` / `sessionStorage`。

### 3. 上手用起来的几处 UI / 交互收口

自己在 Edge 浏览器里把功能从头点到尾测了一遍，抓出了几个平时开发很容易漏掉的问题：

* **标题被截断**：开启主密码后顶部多了一个“锁定”图标，弹窗宽度只有 340px，原本写的 `Tiny2FA Authenticator` 直接被挤成 `Tiny2FA Authenti...`，改成简洁短标题 `Tiny2FA` 后 5 个图标全亮也不截断。
* **锁定时的状态残留**：如果用户在“编辑模式”或者正打开账号二维码弹窗、底下还飘着 Toast 提示时点击锁定，切到解锁页后弹窗或 Toast 还会残留在界面上。锁定动作里顺手把临时态全清了一遍。
* **导入页交互和深色模式统一**：在独立窗口打开导入页，成功导入后不像以前只弹一行小提示让用户迷惑，而是直接给出成功状态卡并附带一键「打开 Tiny2FA」引导（失败才停留在表单改参数）；同时把 `import` / `options` / `permissions` 几个页面全部接入同一套深浅色主题同步。
* **弹窗底部提示（Toast）调色**：在浏览器内置页（如 `edge://settings`）点网页扫码时，因为浏览器的安全策略不能注脚本，底下会弹出提示引导去「导入二维码图片」。最开始是浅黄框配浅黄按钮，看着很土，中文文案还出现了 `普通网 / 页` 跨行断词；后来换成随深浅色主题自适应的卡片，浅色配品牌天蓝轻填充按钮并居中放好，精简成刚好两行字，看着舒服多了。

---

## 五、 每次改动怎么防回归：静态审计 + 12 项真实浏览器 E2E

小工具虽小，每次改完还是不想靠“打开扩展点点看”碰运气。在包里加了两条强制脚本：

### 1. 构建产物静态审计（`scripts/audit-bundle.mjs`）

`npm run verify` 跑完 `tsc`、`biome`、`vitest` 和生产构建后，紧接着检查 `.output/edge-mv3` 目录：

* `manifest.json` 必须为 MV3，且不能混进 `host_permissions`、`oauth2`、`sandbox` 或 `identity` 权限；
* CSP 严禁包含 `unsafe-eval`、`wasm-unsafe-eval`；
* `background.js` 里不能出现 `XMLHttpRequest`（MV3 SW 下不可用，防止第三方库偷偷带进来）；
* 扫描所有产出的 `.js` 和 `.html`，禁止残留源码 `.map` 以及 `dropboxapi`、`googleapis`、`microsoftonline`、`launchWebAuthFlow`、`getAuthToken` 等外部接口关键字。

### 2. 真实 Chromium 扩展端到端测试（`scripts/e2e-extension.mjs`）

用 `playwright-core` 直接以扩展加载模式（`--load-extension=.output/edge-mv3`）拉起浏览器，每次发版前跑一遍 12 项真机校验：

* 确认 MV3 Service Worker 正常拉起；
* 手工新增 TOTP 与 HOTP，拿 RFC 4226 测试向量跑出 `755 224` 校验；
* 验证一键复制 Toast、编辑模式置顶与二维码弹窗渲染；
* 验证主题切换与 `Sync` ↔ `Local` 存储双向迁移；
* 验证设置主密码、锁定、未解锁状态拦截备份导入、输入密码解锁、修改及移除主密码；
* 验证加密/明文 JSON、`otpauth://`、`otpauth-migration://`、本地二维码图片上传共 4 条导入路径；
* 起一个本地测试网页，实测点击卡片向网页输入框自动填充验证码、框选扫码 `Esc` 退出以及宿主页面零报错、零污染。

---

## 六、 最后一公里：Edge 上架与 GitHub Actions 自动发版

打磨完自己用顺手了，顺便把包提交到了 Microsoft Edge Add-ons 商店。目前已经审核通过正式上线，并且跑通了后续版本的自动发版迭代（当前已发布至 `v2.1.5`），可以直接从商店安装：

* **Microsoft Edge Add-ons 商店**：[Tiny2FA Authenticator](https://microsoftedge.microsoft.com/addons/detail/tiny2fa-authenticator/jpcokajaijlillgnidchnfgmacailjem)（支持后续自动更新）
* **项目官网**：[yunitytech.top/tiny2FA](https://yunitytech.top/tiny2FA/)
* **Chrome / Firefox 离线包**：[GitHub Releases](https://github.com/upowerman/tiny2FA/releases/latest)

传商店和配置自动发版时踩了两个挺实用的信息差：

1. **多语言清单要对应上**：扩展的 `_locales` 里只保留了日常真正维护的英文、简体中文、繁体中文三套语言（顺手把不维护的其他语种和死代码全清掉了），在 Partner Center 填 Store listings 时也要按语系逐个填好对应描述和 1:1 图标，清楚写明纯离线不联网和权限用途。
2. **Edge 已经切到 Publish API v1.1**：以前网上很多教程还在教配置 Azure AD 的 Client Secret（v1.0 方式已经废弃），现在只需要在 Partner Center 的 **Publish API** 页面开好凭据拿到 `Client ID` 和 `API Key`，再从扩展 **Overview** 最下方拿到 `Product ID`。
3. **配合 WXT 自带的 `wxt submit` 自动推送**：把 `EDGE_PRODUCT_ID`、`EDGE_CLIENT_ID`、`EDGE_API_KEY` 三个值配进 GitHub 仓库的 **Repository secrets**（千万别直接提交进仓库源码），写好 `.github/workflows/release.yml`：

```yaml
      - name: Submit package to Microsoft Edge Add-ons
        run: |
          EDGE_ZIP="$(ls .output/*-edge.zip | head -n 1)"
          ARGS=(
            --edge-zip "$EDGE_ZIP"
            --edge-product-id "${{ secrets.EDGE_PRODUCT_ID }}"
            --edge-client-id "${{ secrets.EDGE_CLIENT_ID }}"
            --edge-api-key "${{ secrets.EDGE_API_KEY }}"
          )
          if [ "${{ github.event_name }}" = "workflow_dispatch" ] && [ "${{ inputs.dry_run }}" = "true" ]; then
            ARGS+=(--dry-run)
          fi

          npx wxt submit "${ARGS[@]}"
```

第一版审核通过上线之后，这套自动发版链路就已经完全跑起来了——像后续的 `v2.1.4`、`v2.1.5` 更新，改完代码只需要打一个 `v*` 标签推上去，GitHub Actions 就会自动跑验证、生成 Edge / Chrome / Firefox 压缩包、建好 GitHub Release 并直接把 Edge 包传上去提审。唯一需要注意的，就是微软这套 Publish API Key 默认有有效期（大约 72 天），到期回后台点一下 Renew 顺便更新一下 GitHub Secret 就行。

---

## 小结

本来只是因为平时用 Chrome 和 Edge 找不到称手的轻量 2FA 扩展、换电脑又怕麻烦才自己动手写的小工具，实际一轮从底层加密、安全审计、真实浏览器 E2E 测试再到商店自动发布流程走下来，反而觉得把这些基础设施搭稳后特别省心——后面不管自己日常用还是继续小步迭代，心里都有底得多。

项目目前已经正式上线，如果你也有“嫌手机看码麻烦、想要个干净离线且支持浏览器账号同步扩展”的需求，可以直接安装体验或提建议：

* **Edge 商店一键安装**：[Microsoft Edge Add-ons · Tiny2FA Authenticator](https://microsoftedge.microsoft.com/addons/detail/tiny2fa-authenticator/jpcokajaijlillgnidchnfgmacailjem)
* **项目官网与特性演示**：[yunitytech.top/tiny2FA](https://yunitytech.top/tiny2FA/)
* **源码与 Chrome / Firefox 离线包**：[github.com/upowerman/tiny2FA](https://github.com/upowerman/tiny2FA)
