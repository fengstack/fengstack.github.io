---
title: "接入 Cloudflare MCP 后的一次思考：接口很多时，该如何合理封装 MCP？"
description: "前几天在本地接入 Cloudflare 官方 MCP 时，好奇它如何在不撑爆上下文的前提下封装 2,500 多个 API。本文拆解 Cloudflare 的 Code Mode 与业内 4 种主流 MCP 封装思路，梳理海量接口场景下的架构取舍，并给出一套基于 Spring AI 的“3 元工具”轻网关验证 Demo。"
publishDate: 2026-12-10
tags: ["MCP", "AI 智能体", "Spring AI", "Spring Boot", "架构设计"]
readTime: "约 12 分钟"
---

## 引言

前几天在本地 AI 开发工具里接入了 Cloudflare 官方的 MCP Server。接完之后冒出一个很自然的疑问：

Cloudflare 旗下有 173 个产品、2,500 多个 REST API 接口（DNS、Workers、R2、D1、WAF、Zero Trust 等等）。如果把这些接口挨个包装成 MCP Tool，光工具列表的 JSON Schema 就能把大模型的上下文窗口撑爆。可实际用起来，这个 MCP 不仅接入后很轻快，调接口也挺利索。

它到底是怎么把这么多接口塞进 MCP 的？

带着这个好奇，我翻了一遍它落在本地的工具 Schema 定义，又顺带调研了 GitHub、Stripe 等几家大厂的做法，算是把“接口很多时怎么合理提供 MCP”这件事想清楚了一大半。这篇笔记记录这次思考的脉络，也顺手整理了一个基于 Spring Boot + Spring AI 的验证 Demo，用来推演普通 Java 微服务团队（几十到两百个接口）怎么低成本落地类似的思路。

---

## 一、 先看现象：Cloudflare MCP 是怎么藏住 2,500+ 个接口的？

点开本地同步下来的 Cloudflare MCP 工具定义目录，结果挺出人意料——它一共只注册了 **8 个工具**。

去掉 `docs`、`whoami`、`workers_diagram`、`d1_studio`、`usage_alert`、`submit_feedback` 这几个辅助或可视化工具后，真正扛起全部 2,500+ 个 API 调用的，只有 **`search`** 和 **`execute`** 两个核心工具。这就是 Cloudflare 主推的 **Code Mode（沙箱代码模式）**。

如果按传统方式 1:1 暴露全部接口，光工具定义就会吃掉约 **117 万 tokens**；换成 Code Mode 后，服务端只暴露这两个核心工具，定义本身就压到了固定的 **1,000 tokens 左右**（即便算上其他辅助工具也只有几千 tokens）。如果再配合现代 MCP Host 客户端的 Lazy Loading（懒加载，首轮只注入工具名目录，真正调用前才按需读完整 `.json` Schema），接入后对上下文的占用几乎没有体感。

它的工作链路很直观：

```text
+-------------------------------------------------------------------------+
|                    MCP Client / Agent (Host 侧懒加载)                     |
|     仅保留极简目录；核心只暴露 search + execute 2 个工具 (~1k tokens)       |
+-------------------------------+-----------------------------------------+
                                | Streamable HTTP (/mcp) + OAuth Session
                                v
+-------------------------------------------------------------------------+
|                  Cloudflare Remote MCP Server (Code Mode)               |
|                                                                         |
|  1. search(code)  ──▶ 在沙箱执行模型写的 JS，查询已内联展开 $ref 的 OpenAPI |
|                       spec.paths（默认 truncate 在 ~6,000 tokens 以内）   |
|                                                                         |
|  2. execute(code) ──▶ 在 Dynamic Worker (V8 Isolate) 沙箱中执行 JS       |
|                       ├── 仅注入 cloudflare.request() 与 accountId       |
|                       ├── 凭证由会话层托管，模型全程看不到真实 Token       |
|                       ├── 401/403 直接告知缺哪个权限；接近限额主动控速     |
|                       ├── 429 返回等待时长，并在冷却期内本地拦截重复请求   |
|                       └── 沙箱内一次跑完循环/分页/过滤，只吐最终结果摘要   |
+-------------------------------------------------------------------------+
```

细看它的设计，有两处特别值得借鉴：

1. **连“查接口文档”都交给了代码（`search`）**：服务端把所有 `$ref` 预先内联展开后的完整 OpenAPI 注入成全局对象 `spec.paths`，让模型写几行 JS 自己去筛目标接口的路径、参数和返回体，同时通过 `truncate` 参数默认把输出截断在约 6,000 tokens 以内，避免一次宽泛查询把对话上下文塞满。
2. **把多步编排下沉到沙箱（`execute`）**：比如“列出所有域名 → 逐个查 DNS 记录 → 筛出目标 A 记录”，传统工具调用要来回对话七八轮，而在 `execute` 里模型写一段 `async () => { ... }` 一次跑完，只把最终筛出来的几行 JSON 返回对话。

---

## 二、 回到本质：为什么不能把 REST / RPC 接口 1:1 搬成 MCP Tool？

顺着这套设计往回看，把 Swagger 一键批量转成 MCP 之所以在接口一多就不好使，问题主要卡在四处：

1. **固定 Token 税太高**：每个带完整参数 Schema 的 MCP Tool 大约占 250~500 tokens，每轮对话都要带上。一旦挂上 50~100 个工具，还没开始办正事，几万 tokens 就先花出去了。
2. **模型选工具容易“眼花”**：实际用下来，可用工具一超过 15~25 个，尤其遇到 `getOrder`、`queryOrderInfo`、`listOrdersByUser` 这类近义接口时，选错工具、漏填参数的概率会明显上升；不少客户端也会直接截断超出数量上限的工具。
3. **原子接口跟不上大模型推理节奏**：微服务接口习惯拆得很细，给确定性代码调用很舒服，但交给大模型就会退化成一连串串行推理，延迟和成本都很差。
4. **返回值过胖与权限边界模糊**：业务接口经常夹带几十个内部字段，直接透传既浪费上下文又容易泄密；写接口如果不做隔离和二次确认，交给模型直接调也让人不放心。

> 另外有一个容易忽视的细节：**模型看到的是当前会话里所有已挂载 MCP Server 的工具并集**。如果只是把一个 100 个工具的大 Server 拆成 5 个小 Server，然后全挂在同一个 Agent 上，上下文压力并不会有任何改善。

所以做 MCP 封装，并不是把后台接口原样搬出去，而是要在外面包一层：把零散接口聚合成明确意图，划清读写和权限边界，顺便把臃肿的返回体压小。

---

## 三、 横向对比：目前业内封装 MCP 的 4 种常见思路

除了 Cloudflare，我又顺带看了 GitHub、Stripe 等几家大厂的公开架构。目前业内面对多接口场景，做法基本收敛在 4 条路线上：

| 封装思路 | 代表案例 | 核心做法 | 优点 | 门槛 / 局限 |
| :--- | :--- | :--- | :--- | :--- |
| **1. Code Mode（沙箱代码模式）** | Cloudflare MCP | 只暴露 `search(js)` + `execute(js)`，模型写代码查文档并批量调受控 SDK | Token 恒定且极低；天然支持循环、分页与聚合 | 服务端必须具备强隔离代码沙箱（V8 Isolate / Deno / 容器沙箱） |
| **2. Dynamic Toolsets（动态工具集）** | GitHub MCP (`--dynamic-toolsets`) | 初始只露几个发现类元工具，按任务动态启用某个域的工具集（或按启动参数裁剪） | 保留强类型 JSON Schema，不用折腾代码沙箱 | 依赖客户端支持 `notifications/tools/list_changed` 动态刷新；多步串联仍需多轮调用 |
| **3. 精选高频意图 + 受限鉴权** | Stripe / Linear / Notion | 不求全量覆盖，人工收口出 15~25 个高频任务级工具；权限下沉给 OAuth / Restricted Key | 调用准确率高、维护成本低、权限边界清晰 | 长尾接口覆盖不到，更适合核心业务场景 |
| **4. 客户端侧懒加载（Host 协同）** | 现代 CLI / IDE Agent Host | 客户端首轮不塞全量 Schema，只给工具目录索引，模型按需读完 Schema 再调用 | 能有效缓解“同时挂 10 个 MCP Server 导致并集爆炸” | 只省初始定义 Token，解决不了接口太碎和胖响应 |

落回到普通后端研发团队，我们手里大多既不是 2,500 个开放 API，也没有现成的 Dynamic Worker V8 沙箱——最常见的其实是 30~200 个内部中台或微服务接口。

在这个区间里：

* 如果接口 **< 30 个**：直接用思路 3，把同类 CRUD 合成 10~20 个场景级工具，按角色拆出不同端点（如 `/mcp/support-ro`、`/mcp/ops`），分给不同 Agent 挂载就够了。
* 如果接口在 **30~200 个**，又不想引入代码执行沙箱：可以折中吸收 Cloudflare“先搜后调”的思路，做一个轻量的元工具网关——只暴露 `search_apis`、`get_api_schema`、`invoke_api` 3 个工具，把初始工具定义控制在 800 tokens 左右。

---

## 四、 验证 Demo：用 Spring AI 写一个“3 元工具”轻网关

为了验证这个折中思路在 Java 体系里写起来顺不顺手，我基于 Spring Boot 4.x + Spring AI 2.x（`spring-ai-starter-mcp-server-webmvc`）+ Jackson 3 整理了一套最小验证 Demo。

设计上延续了之前写[遥感平台 Spring AI 智能体](/post/spring-ai-rag-pgvector-tool-remote-sensing-agent/)时的解耦原则：**不动存量业务微服务**，单独起一层轻量的 `mcp-api-gateway`，启动后定期拉取下游各微服务的 `/v3/api-docs` 建白名单内存索引，对外永远只挂 3 个 `@McpTool`：

```text
+-------------------------------------------------------------------------+
|                       MCP Client / Agent Host                           |
|          首轮仅加载 3 个 @McpTool 定义 (~800 tokens，不随接口增长)         |
+------------------------------------+------------------------------------+
                                     | Streamable HTTP (/mcp)
                                     | Header: Authorization: Bearer <JWT>
                                     v
+-------------------------------------------------------------------------+
|       mcp-api-gateway (Spring Boot 4.x + Spring AI 2.x WebMVC)          |
|                                                                         |
|  +-------------------------------------------------------------------+  |
|  |  EnterpriseGatewayMcpTools (仅 3 个 @McpTool)                      |  |
|  |  [1] search_apis      [2] get_api_schema      [3] invoke_api      |  |
|  +-----------+--------------------+--------------------+-------------+  |
|              |                    |                    |                |
|              v                    v                    v                |
|  +----------------------------------+   +----------------------------+  |
|  | ApiCatalogRegistry               |   | ApiGatewayExecutor         |  |
|  | - 拉取下游 /v3/api-docs           |   | - 仅认 apiId（封死 SSRF）    |  |
|  | - 白名单 / 黑名单路径边界过滤      |   | - 透传调用方 Authorization   |  |
|  | - 内联展开 $ref（含环检测）        |   | - 写操作默认 dryRun 预演     |  |
|  | - 关键词打分检索（可平滑换向量库）  |   | - 响应白名单裁剪 + 长度截断   |  |
|  +----------------------------------+   | - HTTP 异常转纠错语义提示    |  |
|                                         +-------------+--------------+  |
+-------------------------------------------------------|-----------------+
                                                        | RestClient
                        +-------------------------------+-------------------------------+
                        v                               v                               v
             +--------------------+          +--------------------+          +--------------------+
             |     order-svc      |          |      crm-svc       |          |   inventory-svc    |
             |   /v3/api-docs     |          |   /v3/api-docs     |          |   /v3/api-docs     |
             +--------------------+          +--------------------+          +--------------------+
```

### 1. 配置与属性绑定：显式协议 + 白名单治理（`application.yml` & `McpGatewayProperties.java`）

如果以后要上多副本容器部署，`protocol: stateless` 不在服务端保存会话状态，直接走标准负载均衡最省心；需要服务端主动推进度、下发 `notifications/tools/list_changed` 或走 Elicitation 人工确认时，再切回 `streamable`（对应端点配置块也要从 `stateless` 切到 `streamable-http`）。

```yaml
spring:
  ai:
    mcp:
      server:
        enabled: true
        name: enterprise-api-gateway-mcp
        version: 1.0.0
        type: sync
        protocol: stateless          # 无状态横向扩容；需会话通知/进度推送时改 streamable
        stateless:
          mcp-endpoint: /mcp         # 切 streamable 时改为 streamable-http.mcp-endpoint
        annotation-scanner:
          enabled: true

mcp-gateway:
  max-response-chars: 8000           # 响应硬截断，防大列表塞满上下文
  services:
    - name: order
      base-url: http://order-svc.internal:8080
      openapi-path: /v3/api-docs
      # 默认拒绝原则：只有命中白名单且不在黑名单内的接口才入目录
      allow-path-prefixes: ["/api/v1/orders", "/api/v1/logistics"]
      deny-path-prefixes: ["/api/v1/orders/purge", "/api/v1/orders/export-all"]
      # 响应白名单裁剪（Response Mapper）
      output-fields:
        "order.getOrderDetail": ["orderId", "status", "amount", "currency", "receiverCity", "updatedAt"]
    - name: crm
      base-url: http://crm-svc.internal:8080
      openapi-path: /v3/api-docs
      allow-path-prefixes: ["/api/v1/customers"]
```

对应的配置绑定类用两个 Java `record` 就能搞定，避免下游未配置黑名单或裁剪字段时出现空指针：

```java
import org.springframework.boot.context.properties.ConfigurationProperties;

import java.util.List;
import java.util.Map;

@ConfigurationProperties(prefix = "mcp-gateway")
public record McpGatewayProperties(
        int maxResponseChars,
        List<ServiceConfig> services
) {
    public McpGatewayProperties {
        maxResponseChars = maxResponseChars > 0 ? maxResponseChars : 8000;
        services = services != null ? List.copyOf(services) : List.of();
    }

    public record ServiceConfig(
            String name,
            String baseUrl,
            String openapiPath,
            List<String> allowPathPrefixes,
            List<String> denyPathPrefixes,
            Map<String, List<String>> outputFields
    ) {
        public ServiceConfig {
            allowPathPrefixes = allowPathPrefixes != null ? List.copyOf(allowPathPrefixes) : List.of();
            denyPathPrefixes = denyPathPrefixes != null ? List.copyOf(denyPathPrefixes) : List.of();
            outputFields = outputFields != null ? Map.copyOf(outputFields) : Map.of();
        }
    }
}
```

### 2. 目录索引：拉取 OpenAPI 并内联展开 `$ref`（`ApiCatalogRegistry.java`）

这里直接用 Spring Boot 4.x 内置的 Jackson 3（`tools.jackson.databind` 下的 `JsonMapper` / `JsonNode`）解析 `/v3/api-docs`，不额外引入重依赖。参考 Cloudflare 的做法，建索引时顺手把 `#/components/...` 下的本地 `$ref`（涵盖 `schemas`、`parameters`、`requestBodies`）内联展开，同时用 `visiting` 集合做环检测，防止自引用模型无限递归；定时刷新用 `initialDelayString = "PT5M"` 避开与 `@PostConstruct` 启动瞬间撞车。

```java
import jakarta.annotation.PostConstruct;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

import java.util.*;

@Component
public class ApiCatalogRegistry {

    public record ApiEndpoint(
            String apiId,              // 如 "order.getOrderDetail"
            String service,
            String baseUrl,            // 服务端锁定，禁止模型传任意 URL
            String method,
            String path,               // 如 "/api/v1/orders/{orderId}"
            String summary,
            boolean readOnly,          // GET 视为只读，非 GET 进入写保护
            JsonNode parameters,
            JsonNode requestBody,
            List<String> outputFields
    ) {}

    private final RestClient restClient;
    private final JsonMapper jsonMapper;
    private final McpGatewayProperties props;
    private volatile Map<String, ApiEndpoint> catalog = Map.of();

    public ApiCatalogRegistry(RestClient.Builder builder, JsonMapper jsonMapper, McpGatewayProperties props) {
        // 生产环境应为 RestClient 配置连接与读取超时，避免单个下游挂死拖慢刷新
        this.restClient = builder.build();
        this.jsonMapper = jsonMapper;
        this.props = props;
    }

    @PostConstruct
    @Scheduled(initialDelayString = "PT5M", fixedDelayString = "PT5M")
    public void refreshCatalog() {
        Map<String, ApiEndpoint> next = new LinkedHashMap<>();
        for (var svc : props.services()) {
            try {
                String json = restClient.get()
                        .uri(svc.baseUrl() + svc.openapiPath())
                        .retrieve()
                        .body(String.class);
                JsonNode root = jsonMapper.readTree(json);
                JsonNode components = root.path("components");

                for (var pathEntry : root.path("paths").properties()) {
                    String path = pathEntry.getKey();
                    if (!isAllowed(path, svc)) {
                        continue;
                    }
                    for (var methodEntry : pathEntry.getValue().properties()) {
                        String method = methodEntry.getKey().toUpperCase(Locale.ROOT);
                        if (!Set.of("GET", "POST", "PUT", "PATCH", "DELETE").contains(method)) {
                            continue;
                        }
                        JsonNode op = methodEntry.getValue();
                        String opId = op.path("operationId").asString(
                                (method + "_" + path).replaceAll("[^a-zA-Z0-9]+", "_"));
                        String apiId = svc.name() + "." + opId;
                        String summary = op.path("summary").asString("");
                        if (summary.isBlank()) {
                            summary = op.path("description").asString("");
                        }

                        next.put(apiId, new ApiEndpoint(
                                apiId,
                                svc.name(),
                                svc.baseUrl(),
                                method,
                                path,
                                summary,
                                "GET".equals(method),
                                resolveRefs(op.path("parameters"), components, 0, new HashSet<>()),
                                resolveRefs(op.path("requestBody"), components, 0, new HashSet<>()),
                                svc.outputFields().getOrDefault(apiId, List.of())
                        ));
                    }
                }
            } catch (Exception ex) {
                // Demo 阶段记录告警即可，单服务不可达不阻塞其他服务加载
            }
        }
        this.catalog = Map.copyOf(next);
    }

    /** 30~200 个接口用内存分词打分足够快；后续可平滑换成 VectorStore 语义检索 */
    public List<ApiEndpoint> search(String keyword, String service, boolean readOnlyOnly, int limit) {
        String[] terms = keyword == null ? new String[0] : keyword.toLowerCase(Locale.ROOT).trim().split("\\s+");
        return catalog.values().stream()
                .filter(ep -> service == null || service.isBlank() || ep.service().equalsIgnoreCase(service))
                .filter(ep -> !readOnlyOnly || ep.readOnly())
                .map(ep -> Map.entry(ep, score(ep, terms)))
                .filter(e -> terms.length == 0 || e.getValue() > 0)
                .sorted(Map.Entry.<ApiEndpoint, Integer>comparingByValue().reversed())
                .limit(Math.min(Math.max(limit, 1), 10))
                .map(Map.Entry::getKey)
                .toList();
    }

    public Optional<ApiEndpoint> findById(String apiId) {
        return Optional.ofNullable(catalog.get(apiId));
    }

    private boolean isAllowed(String path, McpGatewayProperties.ServiceConfig svc) {
        boolean inAllow = svc.allowPathPrefixes().stream().anyMatch(p -> matchesPrefix(path, p));
        boolean inDeny = svc.denyPathPrefixes().stream().anyMatch(p -> matchesPrefix(path, p));
        return inAllow && !inDeny;
    }

    /** 路径边界匹配，防止 /api/v1/orders 误放行 /api/v1/orders-admin */
    private boolean matchesPrefix(String path, String prefix) {
        String normalized = prefix.endsWith("/") ? prefix.substring(0, prefix.length() - 1) : prefix;
        return path.equals(normalized) || path.startsWith(normalized + "/");
    }

    private int score(ApiEndpoint ep, String[] terms) {
        String haystack = (ep.apiId() + " " + ep.path() + " " + ep.summary()).toLowerCase(Locale.ROOT);
        int s = 0;
        for (String t : terms) {
            if (ep.apiId().toLowerCase(Locale.ROOT).contains(t)) s += 3;
            if (ep.summary().toLowerCase(Locale.ROOT).contains(t)) s += 2;
            if (haystack.contains(t)) s += 1;
        }
        return s;
    }

    /** 内联展开 #/components/{section}/{name}，兼顾深度上限与循环引用检测 */
    private JsonNode resolveRefs(JsonNode node, JsonNode components, int depth, Set<String> visiting) {
        if (node == null || node.isMissingNode() || depth > 5) {
            return node;
        }
        if (node.isObject() && node.has("$ref")) {
            String ref = node.get("$ref").asString("");
            if (!ref.startsWith("#/components/") || !visiting.add(ref)) {
                return node;
            }
            try {
                String[] parts = ref.substring("#/components/".length()).split("/", 2);
                if (parts.length == 2) {
                    JsonNode target = components.path(parts[0]).path(parts[1]);
                    if (!target.isMissingNode()) {
                        return resolveRefs(target, components, depth + 1, visiting);
                    }
                }
                return node;
            } finally {
                visiting.remove(ref);
            }
        }
        if (node.isObject()) {
            ObjectNode copy = jsonMapper.createObjectNode();
            for (var e : node.properties()) {
                copy.set(e.getKey(), resolveRefs(e.getValue(), components, depth + 1, visiting));
            }
            return copy;
        }
        if (node.isArray()) {
            ArrayNode copy = jsonMapper.createArrayNode();
            for (JsonNode item : node) {
                copy.add(resolveRefs(item, components, depth + 1, visiting));
            }
            return copy;
        }
        return node;
    }
}
```

### 3. 统一执行与治理层（`ApiGatewayExecutor.java`）

这里重点验证四个最容易踩坑的环节：路径与查询参数安全编码、写操作 `dryRun` 预演、调用方 `Authorization` 透传、响应白名单裁剪与报错语义转译。

有一个细节在 Java 里特别容易写错：前面手工对 `pathParams` 做了 `UriUtils.encodePathSegment` 之后，后面为了避免二次编码（把 `%2F` 编成 `%252F`）往往会调 `uriBuilder.build(true)`；但只要调用了 `build(true)`，`queryParams` 就也必须先做 `encodeQueryParam`，否则查询值里带中文或空格会直接抛 `IllegalArgumentException`。

```java
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.util.UriComponentsBuilder;
import org.springframework.web.util.UriUtils;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.Set;

@Service
public class ApiGatewayExecutor {

    private static final Set<String> ENVELOPE_KEYS = Set.of("data", "records", "items", "list", "content");
    private static final Set<String> PAGE_META_KEYS = Set.of("total", "totalCount", "page", "pageNum", "size", "pageSize");
    private static final int MAX_ARRAY_ITEMS = 20;

    private final RestClient restClient;
    private final JsonMapper jsonMapper;
    private final McpGatewayProperties props;

    public ApiGatewayExecutor(RestClient.Builder builder, JsonMapper jsonMapper, McpGatewayProperties props) {
        this.restClient = builder.build();
        this.jsonMapper = jsonMapper;
        this.props = props;
    }

    public Map<String, Object> execute(
            ApiCatalogRegistry.ApiEndpoint ep,
            Map<String, Object> pathParams,
            Map<String, Object> queryParams,
            Map<String, Object> body,
            boolean dryRun
    ) {
        // 1. 严格段编码 pathParams，防 "../" 路径穿越与 null 字面量误拼
        String resolvedPath = ep.path();
        for (var entry : pathParams.entrySet()) {
            if (entry.getValue() == null) {
                continue;
            }
            String safeVal = UriUtils.encodePathSegment(String.valueOf(entry.getValue()), StandardCharsets.UTF_8);
            resolvedPath = resolvedPath.replace("{" + entry.getKey() + "}", safeVal);
        }
        if (resolvedPath.contains("{")) {
            return Map.of("error", "缺少必填路径参数，未替换路径为: " + resolvedPath + "，请先调用 get_api_schema 核对。");
        }

        // 2. 非只读写操作默认走 dryRun 预演，防模型误操作修改数据
        if (!ep.readOnly() && dryRun) {
            return Map.of(
                    "dryRun", true,
                    "message", "该接口为写操作，已拦截执行。请向用户确认参数无误后，传入 dryRun=false 重新调用。",
                    "preview", Map.of("method", ep.method(), "path", resolvedPath, "query", queryParams, "body", body)
            );
        }

        // 3. 透传调用方凭证，严禁写死固定高权限 Token
        String callerAuth = extractCallerAuthorization();
        if (callerAuth == null || callerAuth.isBlank()) {
            return Map.of("error", "当前会话缺少 Authorization 请求头，无法代表用户调用下游接口。");
        }

        // pathParams 已手工编码，queryParams 同样显式编码后再 build(true)，避免二次编码与中文/空格异常
        UriComponentsBuilder uriBuilder = UriComponentsBuilder.fromUriString(ep.baseUrl() + resolvedPath);
        queryParams.forEach((k, v) -> {
            if (v != null) {
                String encodedKey = UriUtils.encodeQueryParam(k, StandardCharsets.UTF_8);
                String encodedVal = UriUtils.encodeQueryParam(String.valueOf(v), StandardCharsets.UTF_8);
                uriBuilder.queryParam(encodedKey, encodedVal);
            }
        });

        try {
            var spec = restClient.method(HttpMethod.valueOf(ep.method()))
                    .uri(uriBuilder.build(true).toUri())
                    .header(HttpHeaders.AUTHORIZATION, callerAuth)
                    .accept(MediaType.APPLICATION_JSON);

            if (!ep.readOnly() && !body.isEmpty()) {
                spec.contentType(MediaType.APPLICATION_JSON).body(body);
            }

            String rawBody = spec.retrieve().body(String.class);
            return shapeResponse(ep, rawBody);

        } catch (RestClientResponseException ex) {
            // 4. 把 HTTP 异常转成模型能看懂的纠错提示，不直接抛原始堆栈
            int code = ex.getStatusCode().value();
            String hint = switch (code) {
                case 400, 422 -> "参数校验失败，请调用 get_api_schema 核对字段类型和枚举值后重试。";
                case 401, 403 -> "当前用户无权访问该接口（RBAC 拒绝），请勿反复重试，直接告知用户缺少对应权限。";
                case 404 -> "目标资源不存在，请核对 ID 或先搜索列表接口确认。";
                case 429 -> "下游触发限流，请稍后重试或缩小查询范围。";
                default -> "下游服务异常（HTTP " + code + "），请将状态反馈给用户。";
            };
            return Map.of("ok", false, "httpStatus", code, "hint", hint, "detail", truncate(ex.getResponseBodyAsString(), 500));
        }
    }

    /** Response Mapper：字段白名单裁剪 + 列表限条 + 总长度截断 */
    private Map<String, Object> shapeResponse(ApiCatalogRegistry.ApiEndpoint ep, String rawBody) {
        if (rawBody == null || rawBody.isBlank()) {
            return Map.of("ok", true, "data", Map.of());
        }
        try {
            JsonNode tree = jsonMapper.readTree(rawBody);
            boolean[] arrayClipped = {false};
            if (!ep.outputFields().isEmpty()) {
                tree = pickFields(tree, Set.copyOf(ep.outputFields()), arrayClipped);
            }
            String compact = jsonMapper.writeValueAsString(tree);
            if (compact.length() > props.maxResponseChars()) {
                return Map.of(
                        "ok", true,
                        "truncated", true,
                        "hint", "响应超出上下文限制，已截断。请缩小时间范围或调小分页条数后重试。",
                        "dataPreview", compact.substring(0, props.maxResponseChars())
                );
            }
            if (arrayClipped[0]) {
                return Map.of(
                        "ok", true,
                        "truncated", true,
                        "hint", "列表结果已截取前 " + MAX_ARRAY_ITEMS + " 条，如需查看完整结果请增加过滤条件或翻页。",
                        "data", tree
                );
            }
            return Map.of("ok", true, "data", tree);
        } catch (Exception e) {
            return Map.of("ok", true, "data", truncate(rawBody, props.maxResponseChars()));
        }
    }

    private JsonNode pickFields(JsonNode node, Set<String> allow, boolean[] arrayClipped) {
        if (node.isArray()) {
            ArrayNode arr = jsonMapper.createArrayNode();
            int count = 0;
            for (JsonNode item : node) {
                if (++count > MAX_ARRAY_ITEMS) {
                    arrayClipped[0] = true;
                    break;
                }
                arr.add(pickFields(item, allow, arrayClipped));
            }
            return arr;
        }
        if (node.isObject()) {
            ObjectNode obj = jsonMapper.createObjectNode();
            for (var e : node.properties()) {
                String k = e.getKey();
                if (ENVELOPE_KEYS.contains(k)) {
                    obj.set(k, pickFields(e.getValue(), allow, arrayClipped));
                } else if (PAGE_META_KEYS.contains(k) || allow.contains(k)) {
                    obj.set(k, e.getValue());
                }
            }
            return obj;
        }
        return node;
    }

    /** WebMVC sync 模式下，@McpTool 与 HTTP 请求在同一线程 */
    private String extractCallerAuthorization() {
        var attrs = (ServletRequestAttributes) RequestContextHolder.getRequestAttributes();
        return attrs != null ? attrs.getRequest().getHeader(HttpHeaders.AUTHORIZATION) : null;
    }

    private String truncate(String s, int max) {
        return (s != null && s.length() > max) ? s.substring(0, max) + "...(truncated)" : s;
    }
}
```

### 4. MCP 工具入口：永远只暴露 3 个 `@McpTool`（`EnterpriseGatewayMcpTools.java`）

```java
import org.springframework.ai.mcp.annotation.McpTool;
import org.springframework.ai.mcp.annotation.McpToolParam;
import org.springframework.stereotype.Component;

import java.util.Map;

@Component
public class EnterpriseGatewayMcpTools {

    private final ApiCatalogRegistry registry;
    private final ApiGatewayExecutor executor;

    public EnterpriseGatewayMcpTools(ApiCatalogRegistry registry, ApiGatewayExecutor executor) {
        this.registry = registry;
        this.executor = executor;
    }

    @McpTool(
            name = "search_apis",
            description = "第一步：按业务关键词或微服务名搜索可用内部 API 目录（仅返回 apiId 和摘要）。调用任何接口前必须先搜索。"
    )
    public Map<String, Object> searchApis(
            @McpToolParam(description = "业务关键词，如 '订单 物流'、'客户 账单'", required = true)
            String keyword,
            @McpToolParam(description = "可选，按微服务域过滤，如 order / crm / inventory", required = false)
            String service,
            @McpToolParam(description = "是否只搜只读查询接口，默认 false", required = false)
            Boolean readOnlyOnly
    ) {
        var hits = registry.search(keyword, service, Boolean.TRUE.equals(readOnlyOnly), 8);
        if (hits.isEmpty()) {
            return Map.of("found", 0, "hint", "未匹配到接口，请改用更宽泛的中文业务词或去掉 service 过滤。");
        }
        var items = hits.stream().map(ep -> Map.of(
                "apiId", ep.apiId(),
                "service", ep.service(),
                "method", ep.method(),
                "readOnly", ep.readOnly(),
                "summary", ep.summary()
        )).toList();
        return Map.of("found", items.size(), "apis", items);
    }

    @McpTool(
            name = "get_api_schema",
            description = "第二步：获取指定 apiId 的完整入参定义（path/query/body Schema）。在调用 invoke_api 前必须先查 Schema。"
    )
    public Map<String, Object> getApiSchema(
            @McpToolParam(description = "由 search_apis 返回的完整 apiId，如 order.getOrderDetail", required = true)
            String apiId
    ) {
        return registry.findById(apiId)
                .<Map<String, Object>>map(ep -> Map.of(
                        "apiId", ep.apiId(),
                        "method", ep.method(),
                        "path", ep.path(),
                        "readOnly", ep.readOnly(),
                        "summary", ep.summary(),
                        "parameters", ep.parameters(),
                        "requestBody", ep.requestBody()
                ))
                .orElseGet(() -> Map.of("error", "未找到 apiId=" + apiId + "，请先调用 search_apis 确认。"));
    }

    @McpTool(
            name = "invoke_api",
            description = "第三步：按 Schema 执行已查到的内部 API。写操作默认 dryRun=true 仅做预演，需用户明确同意后再传 dryRun=false。"
    )
    public Map<String, Object> invokeApi(
            @McpToolParam(description = "目标 apiId", required = true)
            String apiId,
            @McpToolParam(description = "路径参数 Map，如 {\"orderId\": \"ORD-1001\"}", required = false)
            Map<String, Object> pathParams,
            @McpToolParam(description = "URL 查询参数 Map", required = false)
            Map<String, Object> queryParams,
            @McpToolParam(description = "JSON 请求体 Map（仅 POST/PUT/PATCH 使用）", required = false)
            Map<String, Object> body,
            @McpToolParam(description = "写操作预演开关，默认 true；仅在用户明确确认后传 false", required = false)
            Boolean dryRun
    ) {
        var epOpt = registry.findById(apiId);
        if (epOpt.isEmpty()) {
            return Map.of("error", "非法 apiId=" + apiId + "，仅允许调用 search_apis 返回的接口。");
        }
        return executor.execute(
                epOpt.get(),
                pathParams != null ? pathParams : Map.of(),
                queryParams != null ? queryParams : Map.of(),
                body != null ? body : Map.of(),
                dryRun == null || dryRun
        );
    }
}
```

---

## 五、 从 Demo 走向生产，还需要补齐哪些环节？

上面只是一个验证核心思路的最小原型。如果以后真要把这套模式搬进生产中台，有五处细节需要提前补齐：

1. **善用 MCP 的三原语，别什么都往 `Tool` 里塞**
   状态码字典、表结构、业务规则这类静态只读内容更适合做成 `@McpResource`（按 URI 按需读取）；像“故障排查 SOP”这类多步骤固定流程适合写成 `@McpPrompt`，把 `Tool` 留给真正需要动态执行的能力。
2. **写操作不能只靠 `dryRun` 和提示词挡着**
   Demo 里的 `dryRun=true` 只能防模型无意误触，拦不住模型在单轮推理里自己连续调两次、把 `dryRun` 改成 `false`。另外要注意，标准 `Tool Annotations`（`readOnlyHint` / `destructiveHint`）在协议层只是给客户端的提示，客户端并不保证一定弹窗审批。生产上对改价、退款、停服这类敏感变更，硬防线还得落在服务端：例如在预演阶段通过 Redis 签发 60 秒有效的一次性 `confirmToken`（或走有状态协议下的 Elicitation 人工确认），再结合客户端确认提示一起用；至于物理删库、资金划转这类不可逆操作，干脆不进白名单。
3. **统一鉴权上下文传递，别长期绑死在 `ThreadLocal` 上**
   Demo 用 `RequestContextHolder` 取 `Authorization` 只在 WebMVC `type: sync` 同步模式下成立。切到 WebFlux（`type: async`）或在执行器内部开了异步线程池，跨线程就会丢身份。更稳妥的做法是无论 WebMVC 还是 WebFlux，都通过 `TransportContextExtractor` 把请求头显式写入 `McpTransportContext`，再由 `@McpTool` 参数接收传递。
4. **把 URL 控制权和路径边界锁死在服务端**
   任何时候都不要给模型暴露自由填 `url` 的参数。只允许传 `apiId`、由网关反查白名单 `baseUrl + path`，路径前缀校验严格按 `/` 边界匹配（防 `/api/v1/orders` 误放行 `/api/v1/orders-admin`），路径参数与查询参数做好编码，把 SSRF 和路径穿越直接拦在门外。
5. **OpenAPI 注释质量往往比检索算法更值钱**
   接口在百级以内时，给下游 Controller 认真写好 Springdoc `@Operation(summary = "...", description = "...")` 的中文业务含义，比折腾复杂召回算法见效快得多；等后续同义词（比如“运单”和“物流”）真的影响搜索命中率时，只需把 `ApiCatalogRegistry.search()` 内部换成 Spring AI `VectorStore` 向量检索，外面这 3 个 `@McpTool` 的签名一行都不用改。

---

## 结语

顺着 Cloudflare MCP 往下摸了一遍，我对 MCP 的定位清楚了不少：它不是给大模型准备的另一个 Swagger UI，更像是夹在模型有限上下文和庞大后台接口之间的一层信息压缩器。

接口少的时候直接按业务意图聚合，几十上百个微服务接口可以靠轻量的元工具网关兜住，真到了成百上千个开放 API 的量级再考虑上 Code Mode 沙箱。先拿一个最小 Demo 把“查目录 → 读 Schema → 受控调用”这条链路跑通，后面业务怎么扩，心里也就更有数了。
