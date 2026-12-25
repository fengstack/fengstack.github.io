---
title: "用 Cloudflare Workers 把静态 Token MCP 包装成个人智能体连接器：OAuth 2.1 网关设计与 Gemini 避坑"
description: "面对 Muse、Google Gemini 等个人智能体普遍缺少国内应用官方连接器的现状，本文记录基于 Cloudflare Workers 与 @cloudflare/workers-oauth-provider 自建多上游 MCP OAuth 2.1 适配网关（cf-mcp-proxy）的实践：涵盖 RFC 9728 / 8414 / 7591 自动发现与 DCR、单口令防盗用、Streamable HTTP 原生流式透传、按需协议改写，以及接入 Gemini 时踩过的 6 个典型坑。"
publishDate: 2026-12-25
tags: ["MCP", "Cloudflare Workers", "OAuth 2.1", "AI 网关", "TypeScript"]
readTime: "约 18 分钟"
---

## 引言

平时用 Muse、Google Gemini 这类个人智能体时，很快会碰到一个问题：很多国内应用并没有提供现成的官方连接器（Connectors / Connected Apps）。

拿我常用的知乎和腾讯会议来说，它们其实都已经开放了远程 Streamable HTTP MCP，但认证方式主要还是面向脚本或本地桌面客户端，只认静态凭证。比如知乎要求在请求头带 `Authorization: Bearer <secret>` 和秒级时间戳 `X-Request-Timestamp`，腾讯会议要求带 `X-Tencent-Meeting-Token` 和 `X-Skill-Version`。而像 Google Gemini 自定义关联应用（Connected Apps）这类个人智能体连接器，只认标准的 OAuth 2.1 + PKCE (`S256`)，并且依赖一套完整的自动发现流程：

- **RFC 9728**：受保护资源元数据（`/.well-known/oauth-protected-resource/...`）；
- **RFC 8414**：授权服务器元数据（`/.well-known/oauth-authorization-server`）；
- **RFC 7591**：动态客户端注册（DCR，`POST /oauth/register`）。

少了这层标准 OAuth 外壳，国内应用即便开放了远程 MCP，也没法直接挂进个人智能体。

前两篇笔记聊过偏后端和企业基建的 MCP 方案（[Spring AI“3 元工具”轻网关](/post/mcp-large-api-design-thinking-and-spring-demo/) 和 [Higress MCP 网关托管](/post/higress-mcp-gateway-architecture-and-comparison/)），不过到了个人自用场景，为了给几个国内应用补连接器专门租台 VPS 跑一套网关太重了。正好 Cloudflare 推出了声明式的 `cf` CLI（`cloudflare.config.ts`）和官方的 `@cloudflare/workers-oauth-provider`（`1.5.0`），跑在 Cloudflare Workers Free 计划上基本零成本。

于是干脆用 Cloudflare Workers 套了一层多上游适配网关 `cf-mcp-proxy`，把只认静态凭证的国内远程 MCP 统一包装成个人智能体认可的标准 OAuth 2.1 连接器。这篇笔记记录整个网关的协议流程、几个关键实现取舍，以及把知乎和腾讯会议接进 Gemini 时碰到的 6 个坑。

> 说明：下文所有公开域名与配置 ID 均已替换为示例值（如 `zhihu-mcp.example.com`、`wemeet-mcp.example.com`），协议路径、代码逻辑与实测现象均来自线上实际运行环境。

---

## 一、 先补齐协议背景：为什么个人智能体非要 OAuth 2.1 + PKCE (`S256`)？

`OAuth 2.1`、`PKCE (S256)` 再加上 `RFC 9728 / 8414 / 7591 / 8707`，一串编号看着唬人，拆开其实各自只管一件事。

### 1. OAuth 2.1 相比 OAuth 2.0 改了什么？

OAuth 2.1 并没有另起炉灶，它只是把 OAuth 2.0 多年实践里公认的安全规范变成强制项，顺手删掉了几个容易出问题的旧模式：

- **强制启用 PKCE**：所有授权码流程（Authorization Code Flow）都必须带 PKCE，不再允许裸跑；
- **砍掉隐式模式（Implicit）和密码模式（ROPC）**：不再允许把 Token 直接塞进浏览器 URL Fragment，也不允许客户端直接经手用户的账号密码去换 Token；
- **严格校验 `redirect_uri`**：授权请求与换取令牌时的回调地址必须精确匹配，堵住模糊跳转和开放重定向漏洞；
- **禁止在 URL Query 里传 Access Token**：令牌必须通过 `Authorization: Bearer <token>` 请求头传递，避免明文落在代理日志和浏览器历史里；
- **Refresh Token 保护**：要求配合刷新令牌轮换或绑定发送方，降低长期凭证泄露后的风险。

### 2. PKCE (`S256`) 到底在防什么？

授权码模式里，授权页确认后会通过浏览器 `302` 重定向，把一次性授权码 `code` 附在回调地址上送回客户端（例如 `https://oauth-redirect.googleusercontent.com/...?code=xxx&state=yyy`）。

问题在于，如果客户端没有预先配置的固定 `client_secret`（比如移动端、桌面端，或通过 DCR 动态注册的公共客户端），一旦攻击者在跳转链路、浏览器扩展或本地回调端口里截获了 `code`，就能直接拿它去 `/oauth/token` 换出可用的 Access Token。

PKCE（Proof Key for Code Exchange，RFC 7636）给每次授权流程动态绑了一对临时暗号：

```text
[客户端本地]                                              [授权服务器 / Cloudflare Worker]
  1. 生成高熵随机串 code_verifier (留在本地，不发给浏览器)
  2. 计算 code_challenge = BASE64URL(SHA256(code_verifier))
  3. 浏览器打开 /authorize?code_challenge=...&code_challenge_method=S256
                                                         4. 人工确认授权，签发一次性 code
                                                            将 (code, code_challenge) 绑定存入 OAUTH_KV
  5. 浏览器 302 跳回客户端回调地址，带回 code
  6. 后台 POST /oauth/token (携带 code + 原始 code_verifier)
                                                         7. 现场重算 BASE64URL(SHA256(code_verifier))
                                                            与 KV 中记录的 code_challenge 严格比对
                                                         8. 一致则签发 Access / Refresh Token，否则拒绝
```

这里的 `S256` 指的是第 2 步使用 `SHA-256` 哈希再做 `Base64URL` 编码（无填充 `=`），而不是明文传递的 `plain`。即便攻击者在浏览器跳转阶段截走了 `code` 和 `code_challenge`，因为 `SHA-256` 单向不可逆，推不出原始的 `code_verifier`，拿到 `code` 也换不出令牌。

### 3. 为什么远程 MCP 还要配齐那几个 RFC？

传统 OAuth 对接往往要开发者先去平台后台手动建应用、抄 `client_id` / `client_secret`，再填一堆授权和令牌地址。个人智能体想让用户只填一个 MCP URL 就连上，就得把“发现”和“注册”自动化，MCP 授权规范因此配齐了四块：

- **RFC 9728（受保护资源元数据）**：未授权请求打到 `/mcp/zhihu` 返回 `401` 时，通过 `WWW-Authenticate` 指向资源元数据，告诉客户端该找哪台授权服务器、需要哪些 `scope`；
- **RFC 8414（授权服务器元数据）**：客户端读取 `/.well-known/oauth-authorization-server`，自动发现授权、令牌和动态注册端点，以及是否支持 `S256`；
- **RFC 7591（DCR，动态客户端注册）**：客户端不用提前去服务端人工申请账号，首次连接时直接向 `/oauth/register` 提交名称和回调地址换取 `client_id`；
- **RFC 8707（`resource` 资源指示器）**：在授权与换 Token 时显式传入目标 MCP 地址（如 `https://zhihu-mcp.example.com/mcp/zhihu`），保证签发出来的 Token 只对这一个上游资源有效，不会把知乎的 Token 串用到同一个网关下的腾讯会议上。

把这几块拼起来，个人智能体拿到一个 URL 就能走完“发现 → 注册 → PKCE 授权 → 绑定资源拿 Token”的全过程。`@cloudflare/workers-oauth-provider` 把这套状态机、PKCE 校验、元数据端点和 KV 存取都封好了，写网关时只需要管好安全白名单和上游转发。

---

## 二、 整体架构与一次完整的协议握手

网关主要负责接住 OAuth 2.1 授权链路，做一层边缘防护和协议改写，验签通过后再把请求换成上游静态凭证透传出去。

```text
+-----------------------------------------------------------------------------+
|                    Google Gemini (Connected Apps / Client)                  |
+--------------------------------------+--------------------------------------+
                                       | HTTPS (443)
                                       v
+-----------------------------------------------------------------------------+
|           Cloudflare Edge (WAF 自定义规则 + Free 限流规则)                    |
|   拦截非 443 与扫描器路径(/, /api/*)；限流 POST /oauth/register 与 /authorize |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|                  Cloudflare Worker: cf-mcp-proxy                            |
|                                                                             |
|  1. 静态快捷路由 (不实例化 OAuth 服务)                                       |
|     ├── GET /health                ──▶ 健康检查（仅返回已注册上游 ID）       |
|     ├── GET /icons/:provider.png   ──▶ 托管 64x64 图标 (SEP-973, 缓存 24h)   |
|     └── 其余未知路径               ──▶ 快捷 404                              |
|                                                                             |
|  2. OAuth 2.1 协议层 (@cloudflare/workers-oauth-provider + OAUTH_KV)        |
|     ├── GET  /.well-known/oauth-authorization-server       (RFC 8414)       |
|     ├── GET  /.well-known/oauth-protected-resource/mcp/:id (RFC 9728)       |
|     ├── POST /oauth/register   ──▶ DCR + redirect_uri 严格白名单校验        |
|     ├── GET/POST /authorize    ──▶ 中文单口令确认页 + CSRF 事务 Cookie      |
|     └── POST /oauth/token      ──▶ 校验 PKCE(S256) / redirect_uri / resource|
|                                                                             |
|  3. 代理转发层 (ALL /mcp/:provider, 经 OAuthResourceServer 验签放行)         |
|     ├── 请求侧：剥离外部 Authorization/Cookie/CF-* ──▶ 注入上游 Secret      |
|     ├── 响应侧：按需改写 initialize / tools/list，其余原生流式透传           |
|     └── 观测侧：脱敏结构化日志 (屏蔽凭证、仅记 RPC 元数据与耗时)             |
+--------------------+-------------------------------------+------------------+
                     | Bearer + X-Request-Timestamp        | X-Tencent-Meeting-Token
                     v                                     v
      +------------------------------+      +------------------------------+
      |   知乎远程 MCP                |      |   腾讯会议远程 MCP            |
      | developer.zhihu.com/api/...  |      | mcp.meeting.tencent.com/...  |
      +------------------------------+      +------------------------------+
```

在 Gemini 里填入自定义 MCP 端点（例如 `https://zhihu-mcp.example.com/mcp/zhihu`），并把“OAuth 客户端 ID”和“OAuth 客户端密钥”留空后，背后实际发生了一轮 6 步握手：

1. **401 资源发现挑战**：Gemini 先直接探测 `/mcp/zhihu`，`OAuthResourceServer` 拦住未授权请求，返回 `401 Unauthorized` 并在响应头 `WWW-Authenticate` 里附上路径级的 `resource_metadata` 地址：
   `https://zhihu-mcp.example.com/.well-known/oauth-protected-resource/mcp/zhihu`。
2. **拉取资源元数据（RFC 9728）**：Gemini 访问该地址，拿到受保护资源 URL、对应的 `authorization_servers` 以及该上游要求的最小权限范围 `scopes_supported`（知乎为 `zhihu:mcp`，腾讯会议为 `wemeet:mcp`）。
3. **拉取授权服务器元数据（RFC 8414）**：访问 `/.well-known/oauth-authorization-server`，拿到 `/oauth/register`、`/authorize`、`/oauth/token` 端点以及 `S256` PKCE 支持声明。
4. **动态客户端注册（RFC 7591）**：向 `POST /oauth/register` 提交客户端元数据与回调地址列表；网关校验通过后在 `OAUTH_KV` 落库并签发 `client_id`。
5. **人工口令确认授权**：浏览器跳转到 `/authorize`（携带 `code_challenge`、`resource`、`state` 等参数），我在中文确认页核对回调域名并输入自己的 `ADMIN_PASSPHRASE`，点击「同意授权」后 302 带着一次性授权码跳回 Google 回调域。
6. **换取令牌与业务代理**：Gemini 后台用 `code` + `code_verifier` 调 `POST /oauth/token` 换取 Access Token 和 Refresh Token。之后的 `initialize`、`tools/list`、`tools/call` 都带着这个 Bearer Token 访问 `/mcp/:provider`，由网关校验通过后换成上游真实密钥发出。

这套流程跑通之后，客户端侧全程看不到上游的静态 Token，也不会把个人凭证存进第三方平台。

---

## 三、 核心实现里的五个关键设计

整个项目源码不多，十来个 TypeScript 文件，核心取舍集中在下面五块。

### 1. 声明式多上游注册表，扩新服务不动核心代码

为了后面接入第三、第四个静态 Token MCP 时不用反复改代理和路由逻辑，`src/config/providers.ts` 把所有上游差异收敛到一个 `UpstreamProvider` 声明结构里：

```typescript
export type AuthStrategy =
  | { type: "static_bearer"; secretKey: string; timestampHeader?: string }
  | { type: "static_header"; headerName: string; secretKey: string }
  | { type: "query_param"; paramName: string; secretKey: string };

export const PROVIDERS: readonly UpstreamProvider[] = [
  {
    id: "zhihu",
    displayName: "知乎 MCP",
    upstreamUrl: "https://developer.zhihu.com/api/mcp/v1",
    scopes: ["zhihu:mcp"],
    auth: {
      type: "static_bearer",
      secretKey: "ZHIHU_ACCESS_SECRET",
      timestampHeader: "X-Request-Timestamp",
    },
    iconPath: "/icons/zhihu.png",
    iconSizes: ["64x64"],
    toolAnnotationOverrides: {
      global_search: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
      hot_list: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
      zhihu_search: { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
      zhida: { readOnlyHint: true, destructiveHint: false, idempotentHint: false, openWorldHint: true },
    },
    logRpcMeta: true,
    timeoutMs: 120_000,
  },
  {
    id: "wemeet",
    displayName: "腾讯会议 MCP",
    upstreamUrl: "https://mcp.meeting.tencent.com/mcp/wemeet-open/v1",
    scopes: ["wemeet:mcp"],
    auth: {
      type: "static_header",
      headerName: "X-Tencent-Meeting-Token",
      secretKey: "TENCENT_MEETING_TOKEN",
    },
    extraHeaders: { "X-Skill-Version": "v1.1.3" },
    serverDisplayName: "腾讯会议",
    iconPath: "/icons/wemeet.png",
    iconSizes: ["64x64"],
    excludedTools: [
      "check_skill_version",
      "submit_feedback",
      "meeting_attachment_upload_auth",
      "meeting_attachment_upload_notify",
    ],
    timeoutMs: 120_000,
  },
];
```

`src/proxy/auth-inject.ts` 在转发前按配置做两层防御：先写入 `extraHeaders`，再按 `auth.type` 覆盖对应的鉴权头或 Query 参数（保证鉴权头优先级最高）；如果 Cloudflare 环境变量里漏配了对应的 Secret，直接抛出 `MissingUpstreamSecretError` 返回 HTTP `500`，不会带着空凭证往上游瞎打。

后面想再接新的远程 MCP，只需要在 `PROVIDERS` 里加一条配置、在 `cloudflare.config.ts` 里声明对应 `bindings.secret()` 并在控制台配上密钥，重新 `pnpm deploy` 就完事了。

### 2. 四条安全防线：DCR 白名单、单口令、头净化与日志脱敏

个人网关暴露在公网上，就算没写复杂的多用户登录系统，有四条底线也不能松：

- **DCR 严格校验 `redirect_uri`**：开放 `/oauth/register` 不代表谁都能来注册。`src/oauth/dcr.ts` 要求每一个回调地址都必须是 `https:`、不带 `#fragment` 和 `username/password`，并且先做精确的 `origin` 相等比对再检查路径前缀或精确路径，防止 `https://oauth-redirect.googleusercontent.com.evil.com/...` 这类后缀伪造绕过。授权页在 `GET` 和 `POST` 阶段还会对 `redirectUri` 再验一遍。
- **单口令常量时间比对 + CSRF 绑定**：确认页不靠重型账号体系，只认一个 `ADMIN_PASSPHRASE` 密钥，同时复用 `@cloudflare/workers-oauth-provider` 内置的 `beginConsent` / `approveConsent` 事务 Cookie 防 CSRF。比较口令时，用 Web Crypto 先对双方做 `SHA-256` 摘要，再逐字节异或累加，避免明文长度泄露和早退时序差异：

```typescript
export async function timingSafeEqualString(a: string, b: string): Promise<boolean> {
  const [digestA, digestB] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(a)),
    crypto.subtle.digest("SHA-256", encoder.encode(b)),
  ]);
  const bytesA = new Uint8Array(digestA);
  const bytesB = new Uint8Array(digestB);
  if (bytesA.length !== bytesB.length) return false;
  let diff = 0;
  for (let i = 0; i < bytesA.length; i++) {
    diff |= (bytesA[i] ?? 0) ^ (bytesB[i] ?? 0);
  }
  return diff === 0;
}
```

- **请求/响应头净化**：向 MCP 上游转发前，`sanitizeRequestHeaders` 剥离掉外层 OAuth 的 `Authorization`、`Cookie`、`Host`、hop-by-hop 头以及 `CF-*`、`X-Forwarded-*`，保留 `Content-Type`、`Accept` 和 `Mcp-Session-Id` 等协议头；响应回传时 `sanitizeResponseHeaders` 剥离 `Set-Cookie`、`Content-Encoding`、`Content-Length`，免得改写响应体后长度错位或把上游 Cookie 漏回给客户端。
- **日志强制脱敏**：`src/utils/logger.ts` 对结构化日志对象递归检查键名，命中 `authorization|cookie|secret|passphrase|password|token|code_verifier|^code$` 一律替换为 `[redacted]`；同时在 `cloudflare.config.ts` 中开启 `observability.redactQueryString: true`，防止 OAuth 回调参数明文写进平台日志。

### 3. 按需改写与原生流式透传共存

Streamable HTTP MCP 既可能返回普通 JSON，也可能在耗时查询或流式输出时返回 `text/event-stream`。如果代理层图省事把所有响应都 `await upstreamRes.text()` 读进内存，SSE 流式体验直接就废了，还会拖高内存占用。

`src/proxy/forward.ts` 的策略是默认零缓冲透传，只对需要改写或诊断的轻量 JSON-RPC 请求做定点截获：

1. 只有 `POST` + `application/json` 且当前上游配置了 `serverDisplayName` / `iconPath` / `excludedTools` / `toolAnnotationOverrides` / `logRpcMeta` 时，才读取请求体解析 JSON-RPC `method`。
2. 响应返回后，仅当上游状态码为 `2xx` 且命中 `initialize` 改写、`tools/list` 改写，或开启了 `logRpcMeta` 的 JSON 响应时，才读入文本做改写或提取元数据。
3. 改写逻辑同时兼容 `application/json`（含批处理数组）和 `text/event-stream` 中的 `data:` 行：
   - `initialize`：按配置覆写 `serverInfo.name / title`（比如腾讯会议上游原始名不够直观，改成「腾讯会议」），并按 SEP-973 规范注入 `serverInfo.icons`（图标 PNG 字节直接打包在 `src/config/icons.ts`，通过 `/icons/<provider>.png` 托管并带 `Cache-Control: public, max-age=86400`）。
   - `tools/list`：按 `excludedTools` 过滤掉腾讯会议里不适合云端对话调用的 4 个内部/本地专用工具（`check_skill_version`、`submit_feedback`、`meeting_attachment_upload_auth`、`meeting_attachment_upload_notify`），再按 `toolAnnotationOverrides` 合并修正工具注解。
4. 其余所有请求（包括全部非改写场景的 SSE 流）直接 `new Response(upstreamRes.body, ...)` 原生流式透传，配合 `AbortSignal.timeout(timeoutMs)` 做上游超时保护，超时返回 `504`，网络失败返回 `502`。

### 4. 为 Cloudflare Free 计划做减法与边缘防护

跑在 Workers Free 计划上，最需要盯紧两件事：单次请求 `10ms` 的 CPU 时间上限，以及免费版 KV 每日写入配额。项目里顺手做了几处针对性收口：

- **按不可变配置缓存协议实例**：`src/index.ts` 把 `OAuthAuthorizationServer`、各上游的 `OAuthResourceServer` 以及 `/health` 响应 JSON 缓存在模块级 `Map` 里（以 `origin + ALLOWED_REDIRECT_PREFIXES` 为键，不含请求级状态），避免每次进请求都重新构建实例和校验配置。
- **压低无谓的 KV 写入**：个人自用场景把 `accessTokenTTL` 从默认的 `1h` 调宽到 `24h`（`refreshTokenTTL` 设为 90 天、空闲过期 30 天），大幅降低高频续期带来的 KV 写放大；同时把用不到的 CIMD（Client ID Metadata Document）显式关闭（`clientIdMetadataDocumentEnabled: false`），防止恶意客户端伪造 `https://` 开头的 `client_id` 诱发 Worker 出站抓取并写爆 KV。
- **提前拦截扫描流量**：入口对非 `/authorize`、`/mcp/*`、`/.well-known/*`、`/oauth/*` 的路径直接短路返回 `404`；再往前一层，在 Cloudflare Zone 级配了一条 WAF 自定义规则拦截非 443 端口和 `/`、`/api/*` 等常见扫描器探测（直接 `403`，连 Worker 调用次数都不消耗），外加一条 Free 版限流规则保护 `POST /oauth/register` 和 `/authorize`（10 秒内最多 5 次）。Tracing 采样率则压到 `5%`（`headSamplingRate: 0.05`）。

```typescript
// cloudflare.config.ts 核心声明片段（已脱敏）
export default defineConfig({
  accountId: "<your-cloudflare-account-id>",
  worker: {
    name: "cf-mcp-proxy",
    entrypoint,
    compatibilityDate: "2026-12-24",
    compatibilityFlags: ["nodejs_compat", "global_fetch_strictly_public"],
    domains: ["zhihu-mcp.example.com", "wemeet-mcp.example.com"],
    observability: {
      enabled: true,
      redactQueryString: true,
      logs: { enabled: true },
      traces: { enabled: true, headSamplingRate: 0.05 },
      issues: { enabled: true },
    },
    env: {
      PUBLIC_BASE_URL: bindings.text("https://zhihu-mcp.example.com"),
      ALLOWED_PUBLIC_ORIGINS: bindings.text(
        "https://zhihu-mcp.example.com,https://wemeet-mcp.example.com",
      ),
      ALLOWED_REDIRECT_PREFIXES: bindings.text(
        [
          "https://oauth-redirect.googleusercontent.com/",
          "https://oauth-redirect-sandbox.googleusercontent.com/",
          "https://oauth-redirect-test.googleusercontent.com/",
          "https://vertexaisearch.cloud.google.com/oauth-redirect",
        ].join(","),
      ),
      OAUTH_KV: bindings.kv({ id: "<your-kv-namespace-id>" }),
      ADMIN_PASSPHRASE: bindings.secret(),
      ZHIHU_ACCESS_SECRET: bindings.secret(),
      TENCENT_MEETING_TOKEN: bindings.secret(),
    },
  },
});
```

生产密钥全部在 Cloudflare 控制台「变量和密钥」以 Secret 类型托管，使用 `cf deploy` 重新部署不会覆盖控制台已配好的 Secret；本地只有在跑 `cf dev` 时才需要从 `.dev.vars.example` 复制 `.dev.vars`。

### 5. 不用启动 Wrangler 也能跑的 25 项快速单测

写 Workers 网关时，如果每次改完一行校验都要拉起本地运行时再手动去 Gemini 点一遍绑定，调试周期会非常长。

我在 `vitest.config.ts` 里加了一个不到 15 行的虚拟模块插件，把 `@cloudflare/workers-oauth-provider` 内部引用的 `cloudflare:workers` 桩成一个空的 `WorkerEntrypoint`，测试里再用内存 `Map` 模拟 `KVNamespace`，直接调用 `worker.fetch()` 就能在纯 Node 环境下把整套端到端路由和协议流程跑完：

```typescript
// vitest.config.ts
export default defineConfig({
  plugins: [
    {
      name: "mock-cloudflare-workers",
      resolveId(id) {
        if (id === "cloudflare:workers") return "\0cloudflare:workers";
      },
      load(id) {
        if (id === "\0cloudflare:workers") {
          return "export class WorkerEntrypoint {}";
        }
      },
    },
  ],
  test: {
    environment: "node",
    server: {
      deps: { inline: ["@cloudflare/workers-oauth-provider"] },
    },
  },
});
```

目前 3 个测试文件共 25 项用例（DCR 域名伪造拦截、鉴权注入、Header 净化、JSON/SSE 改写、RFC 8414/9728 发现、401 挑战、多子域隔离、CSP 回归）跑完只需要几百毫秒，每次修完一个线上坑都会立刻补进测试里。

---

## 四、 接入 Google Gemini 踩过的 6 个真实坑

代码本身不复杂，花时间的主要是和 Google Gemini 真机联调。下面 6 个问题都是上线实测时碰到的。

### 坑 1：Gemini 发起 DCR 时会一口气注册 3 套回调域名

最开始只把消费端常见回调域 `https://oauth-redirect.googleusercontent.com/` 放进了白名单，结果在 Gemini 页面点「下一个」直接报错：「服务器拒绝了 Google 重定向网址」。

翻 Worker 日志才发现，消费端 Gemini 调 `POST /oauth/register` 时，会在 `redirect_uris` 数组里同时提交 3 个域名：

- `https://oauth-redirect.googleusercontent.com/`
- `https://oauth-redirect-sandbox.googleusercontent.com/`
- `https://oauth-redirect-test.googleusercontent.com/`

再加上企业端使用的 `https://vertexaisearch.cloud.google.com/oauth-redirect`，这四条必须全部列入 `ALLOWED_REDIRECT_PREFIXES`。只要漏掉其中任意一个，`validateClientRegistration` 就会拒掉整次动态注册。

### 坑 2：授权页 CSP 写 `form-action 'self'` 会把 302 回调直接卡死

写授权确认页时习惯性地加了一套很严的 `Content-Security-Policy`：

```text
default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'
```

结果在 Chromium 内核浏览器（Chrome / Edge）里输完口令点「同意授权」，表单 POST 到了 `/authorize`，服务端明明正常返回了 `302` 指向 `https://oauth-redirect.googleusercontent.com/...`，浏览器却原地卡死不动。

原因是 Chromium 会把 `form-action` 同样作用在表单提交后返回的 `302` 重定向目标上。`form-action 'self'` 直接拦掉了跳回 Google 回调域的重定向；见页面没反应再点一次按钮，授权事务句柄已经被消费，就会收到 `400` 报错。

修法分两步：
1. 授权页 CSP 放宽为 `form-action 'self' https:`，合法回调域的安全边界由后端 `isRedirectUriAllowed` 在 `GET` 与 `POST` 两侧严格兜底。
2. 针对 Edge 等浏览器偶发的双击或连发请求（会导致第一次 `canceled`、第二次 `400 already used`），页面里嵌入了一小段防重提交脚本，并通过精确的 `script-src 'sha256-...'` 哈希放行。表单触发 `submit` 后用 `setTimeout(..., 0)` 禁用按钮并切换文案为「正在处理…」，注意不能在同步回调里直接禁用按钮，否则浏览器不会把按钮自带的 `name="action" value="approve"` 一起提交出去。

### 坑 3：Gemini 按域名去重，还会按域名缓存首次显示名

原本的计划是一个域名挂多路径，比如：

- `https://mcp.example.com/mcp/zhihu`
- `https://mcp.example.com/mcp/wemeet`

知乎接上去一切正常，紧接着加腾讯会议时，Gemini 直接弹出提示：「已关联此 MCP 服务器。」

验证下来，Gemini 的自定义关联应用是按 hostname 去重，而不是按完整 URL 路径去重。同一个域名底下挂再多 `/mcp/<id>`，也只能关联一个。

解法是给同一个 Worker 绑定多个独立二级子域名（`zhihu-mcp.example.com`、`wemeet-mcp.example.com`），不要用三级子域名（如 `zhihu.mcp.example.com`），因为 Cloudflare Free 版的 Universal SSL 默认只覆盖一级泛域名 `*.example.com`。

代码层配合做了按请求 `origin` 隔离：在 `ALLOWED_PUBLIC_ORIGINS` 白名单里的域名，网关会按当前请求的 `origin` 生成各自独立的 OAuth `issuer`、`authorization_endpoint` 和 `resource_metadata`，并按 `origin` 分桶缓存实例；如果是白名单之外伪造的 Host，网关不会为它创建对应的协议实例，而是回退到默认 `origin`，由 `@cloudflare/workers-oauth-provider` 因 Host 与 `issuer` 不匹配直接返回 `404`。

另外顺手发现一个细节：Gemini 会把域名哈希成固定的连接器 ID，并强缓存首次连接时拿到的 `serverInfo.name`。如果中途改了 `serverDisplayName` 想刷新显示名，哪怕解绑重连原域名也可能还是旧名字，最干脆的办法就是换一个新的二级子域名重新绑定（顺便清理旧域名的 KV 记录）。

### 坑 4：上游把只读搜索工具标成了 `destructiveHint: true`

接好知乎 MCP 后，协议握手和 `tools/list` 都通了。Cloudflare 边缘访问 `https://developer.zhihu.com/api/mcp/v1` 实测比较稳定（`initialize` 约 295ms、`notifications/initialized` 约 344ms、`tools/list` 约 633ms），没有碰到 WAF 拦截，自动注入 `X-Request-Timestamp` 也正常。

但看 `tools/list` 返回的元数据时发现了不对劲：知乎上游把 `hot_list`、`zhihu_search`、`global_search` 这些纯只读查询接口全标成了 `readOnlyHint: false, destructiveHint: true`。对严格遵守 MCP Tool Annotations 的客户端来说，看到 `destructiveHint: true` 要么反复弹窗让用户确认，要么直接拒绝自动调用。

在网关层的 `toolAnnotationOverrides` 里把这几个工具统一覆写为 `readOnlyHint: true, destructiveHint: false`，问题就消掉了。腾讯会议那边类似，顺手通过 `excludedTools` 隐藏了 4 个云端对话用不到的本地/反馈类工具，省得白占模型上下文。

### 坑 5：HTTP 200 里藏着“假成功”的鉴权失败

排查知乎 `tools/call` 报错时踩过另一个反直觉的点：上游凭证失效或格式不对时，上游没有返回 `401` 或 `403`，而是返回了 HTTP `200`，把真正的报错塞在 MCP 结果体里：

```json
{
  "jsonrpc": "2.0",
  "id": 3,
  "result": {
    "isError": true,
    "content": [
      {
        "type": "text",
        "text": "{\"code\":-1,\"message\":\"Authorization failed\",\"data\":null}"
      }
    ]
  }
}
```

如果日志里只记 HTTP 状态码，监控面板上全是一片 `200 OK`，根本看不出上游已经鉴权失败了。

为了既能排障又不把个人聊天内容和检索结果打进日志，我在 `forward.ts` 里给需要诊断的上游加了开关 `logRpcMeta: true`：只提取 `rpcMethod`、`toolName`、`toolCount`、`rpcErrorCode`、`isError`、`upstreamCode` 和截断到 120 字符的 `upstreamError` 写进 `upstream_proxied` 日志，完全不记录请求参数和正常响应正文。

### 坑 6：在 Gemini 对话里用自定义 MCP，小心和内置搜索抢路由

全部连上之后，在 Gemini 对话框里直接问“知乎今天热榜有什么”，有时候模型根本不调刚接好的知乎 MCP，而是顺手走了内置的网页搜索。

实测下来，在对话里显式输入 `@知乎`（或者在「自定义 → 关联应用」里点开对应连接器选「立即使用」）能强制把该连接器挂进当前上下文；只要首轮挂载成功，同一段对话里的后续追问就不用再每次手动 `@` 了。

---

## 五、 适用边界与小结

最后把这套方案的边界划清楚：

- **适合什么场景**：个人或极小团队把原生只支持静态 Bearer Token / API Key / 自定义请求头的国内远程 MCP，低成本包装成标准 OAuth 2.1 连接器，接进 Google Gemini、Muse 等支持自定义远程 MCP 连接器的个人智能体；顺带在边缘层做工具裁剪、注解修正、图标托管和日志脱敏。
- **不适合什么场景**：它是基于单口令确认和 Cloudflare Workers Free 计划配额设计的轻量个人网关。如果面对企业多租户权限体系、按角色动态裁剪工具、复杂后端编排，或者要把几百个存量 REST/OpenAPI 批量托管成 MCP，更稳妥的路子还是前面两篇里讨论的 [Higress MCP 网关](/post/higress-mcp-gateway-architecture-and-comparison/) 或独立应用层聚合服务。

写完这套网关再回头看，MCP 协议本身不复杂，真正在接入时卡住人的，大多是 OAuth 发现细节、浏览器 CSP 行为、客户端去重规则，以及上游工具标注和错误格式这些边角问题。在边缘层放一个几百行代码的代理，把这些差异提前抹平，日常在 Gemini 里用国内 MCP 顺手得多。
