---
title: "从 Spring 轻网关到 Higress：MCP Server 托管的网关层架构拆解与选型思考"
description: "上一篇用 Spring AI 写了个“3 元工具”轻网关。如果把 MCP 托管放到网关层做，Higress 是另一条路子：本文拆解它的 Wasm-Go mcp-server 插件、OpenAPI 转译、两段式鉴权、动态工具裁剪与 Redis 会话机制，并和自研轻网关做取舍对比。"
publishDate: 2026-12-24
tags: ["MCP", "Higress", "AI 网关", "Wasm", "架构设计"]
readTime: "约 14 分钟"
refLink:
  text: "参考开源项目：alibaba/higress"
  url: "https://github.com/alibaba/higress"
---

## 引言

上一篇笔记 [《接入 Cloudflare MCP 后的一次思考：接口很多时，该如何合理封装 MCP？》](/post/mcp-large-api-design-thinking-and-spring-demo/) 里，我顺着 Cloudflare Code Mode 的思路，用 Spring Boot 和 Spring AI 手写了一套“3 元工具”轻网关 Demo（只暴露 `search_apis`、`get_api_schema`、`invoke_api`）。

写完 Demo 之后顺着第五节的清单往下推，很快就发现一个现实问题：真要把这套东西放进生产环境，最耗精力的往往不是那 3 个 `@McpTool`，而是包在外面的各种配套杂活：

- 多租户 JWT 校验与后端凭证隔离；
- 按调用方或工具粒度的 QPS 限流和配额控制；
- 每次调用的审计日志、耗时和 Token 指标；
- 兼容早期 `HTTP+SSE` 长连接与新版 `Streamable HTTP` 协议；
- 响应体按字段裁剪，最好改个配置就能生效，不用每次重启 Java 服务。

这些其实全都是网关层本来就该干的事。如果后端本来就混着 Java、Go、Python 多套技术栈，每接一批新业务都要重新攒一套“胶水聚合网关”，维护起来会非常吃力。

顺着这条线，我去看了一遍开源网关 **Higress** 在 MCP（Model Context Protocol）上的做法。它基于 Envoy 和 Istio，靠 Wasm-Go 插件把 MCP Server 的协议转换和流量治理直接放进了网关层。这篇笔记把它的几处关键机制拆开看看，也对照上一篇的 Spring 轻网关思路，理一下两者的边界。

---

## 一、 把 MCP 托管下沉到网关层，架构重心变了什么？

在自研轻网关模式里，MCP Server 是一个独立的应用进程：自己接住客户端的 `/mcp` 请求，自己维护目录索引，再通过 `RestClient` 调下游微服务。如果公司里已经跑着一层 API 网关，就会出现“外层网关 → 内层 MCP 胶水网关 → 业务微服务”的双重代理链路。

Higress 的做法是**让网关本身直接充当 MCP Server 运行时**。请求进入 Envoy 数据面后，由运行在网关进程沙箱里的 Wasm-Go 插件（`mcp-server`）接管 MCP 协议栈：

```text
+-------------------------------------------------------------------------+
|                    AI Client / Agent Host                               |
|        (Cursor / Dify / Spring AI Client / 自研智能体框架)               |
+------------------------------------+------------------------------------+
                                     | Streamable HTTP (/mcp) 或 GET /sse + POST
                                     v
+-------------------------------------------------------------------------+
|                 Higress AI Gateway (Envoy + Istio)                      |
|                                                                         |
|  1. 入口治理链 (Native Envoy / Wasm Filters)                             |
|     ├── 身份认证：JWT / Key Auth / OAuth2                                |
|     ├── 清洗伪造头 + 写入动态工具白名单 (x-envoy-allow-mcp-tools)          |
|     └── 限流、安全审计、可观测性指标采集                                  |
|                                                                         |
|  2. 核心托管层 (mcp-server Wasm-Go 插件)                                 |
|     ├── [rest 模式]：解析 JSON-RPC ──▶ Go Template + GJSON 请求/响应映射 |
|     ├── [mcp-proxy 模式]：透明代理远端原生 MCP Server                    |
|     └── 凭证治理：Client 凭证校验与下游 API Key / Token 注入或透传        |
|                                                                         |
|  3. 分布式会话层 (有状态 SSE / 旧版 Streamable HTTP 时启用)               |
|     └── Redis (存储 Mcp-Session-Id 路由状态 + Pub/Sub 跨副本消息分发)     |
+--------------------+---------------------------------+------------------+
                     | HTTP/REST                       | MCP (SSE / HTTP)
                     v                                 v
      +------------------------------+      +-----------------------------+
      |    存量 REST / OpenAPI 微服务  |      |   独立 Remote MCP Server    |
      | (Java / Go / Python 异构服务) |      | (需复杂编排或专有运行时能力)  |
      +------------------------------+      +-----------------------------+
```

这个结构里最核心的设计是 `mcp-server` 插件提供的两种托管模式（`server.type`）：

1. **`rest` 模式（默认）：零代码 REST-to-MCP 转换**
   把下游已有的 RESTful 接口直接声明成 MCP Tool。AI 客户端发过来标准的 `tools/list` 或 `tools/call` JSON-RPC 请求，Wasm 插件在网关内存里完成参数校验与模板渲染，直接转化成 HTTP 请求发往后端微服务，拿到后端 JSON 后再按模板裁成干净文本返给模型。后端业务服务完全不知道 MCP 的存在。
2. **`mcp-proxy` 模式：原生 MCP 代理与统一治理**
   如果企业内部已经有了独立开发的远端 MCP Server（比如自己用 Python MCP SDK 或 Spring AI 写的复杂工具服务），Higress 可以直接把它们代理到统一域名下，顺便补齐外层的认证、限流、审计和跨实例会话路由。

换句话说，网关只管协议转换、认证和限流这些通用活，具体的业务逻辑还是留在后端服务里。

---

## 二、 Higress MCP 架构的四个核心机制

### 1. OpenAPI 自动转译与声明式响应瘦身

存量系统大多已经有 OpenAPI（Swagger）3.0/3.1 文档。Higress 生态提供了配套命令行工具 **`openapi-to-mcpserver`**，可以直接把 OpenAPI 文档批量转换成 `mcp-server` 插件识别的 YAML 配置：

```bash
# 安装转换工具
go install github.com/higress-group/openapi-to-mcpserver/cmd/openapi-to-mcp@latest

# 将 Swagger / OpenAPI 规范转换为 Higress MCP 插件配置
openapi-to-mcp --input order-api.yaml --output order-mcp.yaml --server-name order-service-mcp
```

比起自动生成这一步，更有意思的是它产出的三段式结构：`args`、`requestTemplate` 和 `responseTemplate`。

在上一篇的 Spring Demo 里，为了避免后端接口返回几十个冗余字段撑爆模型上下文，我在 `ApiGatewayExecutor` 里手写了 `pickFields()` 做 JSON 字段白名单过滤。而在 Higress 里，这件事完全通过 **Go Template + GJSON** 声明式完成，并且依赖 Wasm 插件支持无损热更新。

沿用上一篇订单查询的例子，一个典型配置长这样：

```yaml
server:
  name: "order-service-mcp"
  type: "rest"
  timeout: 5000
  securitySchemes:
    - id: ClientBearerAuth
      type: http
      scheme: bearer
    - id: BackendBearerAuth
      type: http
      scheme: bearer
  config:
    internalCaller: "higress-mcp-gateway"

allowTools:
  - "get_order_detail"

tools:
  - name: "get_order_detail"
    description: "根据订单号查询订单当前状态、实付金额与收货城市，只读查询。"
    args:
      - name: "orderId"
        description: "订单编号，例如 ORD-1001"
        type: "string"
        required: true
    security:
      id: ClientBearerAuth
      passthrough: true
    requestTemplate:
      url: "http://order-svc.internal:8080/api/v1/orders/{{.args.orderId}}"
      method: "GET"
      headers:
        - key: "X-Gateway-Source"
          value: "{{.config.internalCaller}}"
      security:
        id: BackendBearerAuth
    responseTemplate:
      body: |
        - **订单号**: {{.orderId}}
        - **状态**: {{.status}}
        - **实付金额**: {{.amount}} {{.currency}}
        - **收货城市**: {{.receiverCity}}
        - **更新时间**: {{.updatedAt}}
```

这样拆开配有两个实在的好处：

- **URL 模板锁死在服务端**：模型只能往 `{{.args.orderId}}` 填参数，请求目标地址由配置固定死，从机制上堵住模型传任意 URL 触发 SSRF 的路子。
- **返回体从“肥 JSON”压成几行文本**：不少业务接口外层套了 `code / msg / data / traceId`，内层对象又带了二三十个字段。用 `responseTemplate.body` 直接裁成 5 行 Markdown，既省 Token，也免得无关字段干扰模型判断。如果不想重写整个响应，还可以用 `prependBody` 或 `appendBody` 在原文前后补说明。

### 2. 两段式鉴权隔离与运行时动态工具裁剪

写上一篇 Spring Demo 时我踩过一个坑：WebMVC 同步模式下用 `RequestContextHolder` 拿 `Authorization` 没问题，可一旦切到异步或线程池，跨线程就会丢调用方身份。另外，如果客服和运维共用同一个 `/mcp` 端点，也得防止把运维工具亮给客服模型看。

Higress 在过滤链上把认证和工具可见范围拆成了两段：

1. **入口与出口凭证分离（`securitySchemes` + `passthrough`）**
   Client 到 Higress 这一段由网关前置的 JWT Auth / Key Auth / OAuth2 插件做入口校验；Higress 到后端这一段则按需选择两种方式。如果后端自己要拿原始用户令牌做 RBAC 校验，就在 `tools[].security` 里配 `passthrough: true` 把客户端凭证提取并透传过去（`mcp-proxy` 模式下可以直接开 `server.passthroughAuthHeader: true` 透传 `Authorization`）；如果后端是老系统、只认固定内部密钥，就把密钥放到 `server.config` 里由网关代填，模型全程碰不到真实凭证。
2. **用内部请求头动态裁剪工具（`x-envoy-allow-mcp-tools`）**
   除了配置里的静态 `allowTools` 白名单，`mcp-server` 插件还会读一个特殊的内部请求头 `x-envoy-allow-mcp-tools`。前置鉴权插件验完用户 JWT 后，可以按租户或角色算出当前用户能用的工具列表并写进这个 Header；后面 `mcp-server` 响应 `tools/list` 和处理 `tools/call` 时，就会照着这个清单做过滤。

这样一来，单个 `/mcp` 入口就能按不同角色给出不同的工具视图，不用为每个角色单独起一套服务。

### 3. 协议演进与多副本扩容：SSE、Streamable HTTP 与 Redis 会话

之前排查 [Spring Cloud Gateway 处理大模型 SSE 流式超时异常](/post/spring-cloud-gateway-webmvc-sse-stream-abort-rca/) 时，就踩过 Servlet 网关扛长连接的坑。到了 MCP 场景，连接状态的问题比普通流式接口更麻烦。

MCP 在传输层经历了一轮明显演进：

- **早期 HTTP + SSE 双通道**：客户端先向 `/sse` 发起 `GET` 建立长连接收消息，再用 `POST` 向服务端发指令，服务端的上下文和连接强绑定在**同一个实例内存**里。一旦后端或网关在 Kubernetes 里扩成 3 个副本，负载均衡把下一次 `POST` 调度到另一个 Pod，会话当场就断了。
- **新版 Streamable HTTP 单端点**：统一收口到一个 `/mcp` 端点，支持常规请求直接返回 HTTP 200 JSON，仅在需要长耗时流式响应或服务端通知时按需升级为 `text/event-stream`，并向无状态请求-响应模型靠拢（去掉对强会话的依赖）。

Higress 在架构上做了双模兼容来平滑度过这个过渡期：

```text
  [有状态 SSE / 携带 Mcp-Session-Id 的 Streamable HTTP]
     Client GET /sse ──▶ Pod A (连接驻留) ──▶ 写入 Redis 会话与路由映射
     Client POST     ──▶ Pod B (负载均衡漂移) ──▶ 查 Redis ──▶ Pub/Sub 投递回 Pod A

  [纯无状态 Streamable HTTP]
     Client POST /mcp ──▶ 任意 Pod (Round Robin 直接处理，无需依赖 Redis 会话)
```

对于还依赖有状态连接的老版本客户端或远端服务，Higress 借助 Redis 键值存储与 Pub/Sub 机制，把连接状态从单机内存里剥离出来，解决跨 Pod 路由漂移和断线重连问题；而当客户端和服务端都切到完全无状态的 Streamable HTTP 后，请求可以直接走标准 HTTP 负载均衡横向扩展，Redis 的耦合也能顺势摘掉。

### 4. 为什么用 Wasm-Go 跑在 Envoy 里？

Higress 把插件用 Go 写好编译成 WebAssembly（Wasm）加载进 Envoy，相比在 Java 网关进程里写 Filter，有两个实际好处：

- **改配置不用踢断长连接**：调整 `mcp-server` 的工具定义、裁剪模板或限流规则时可以热更新，正在跑的 SSE 长连接不会因为重启进程全断掉。
- **沙箱隔离和轻量复用**：常见工具集能直接打进一个 `.wasm` 文件在网关内存里就地执行，省一次跨容器网络跳数；单个插件出异常也不会直接把整个 Envoy 进程拖垮。

---

## 三、 回到上一篇的难题：Higress 怎么应对“几百上千个 API”？

不过回到上一篇最核心的问题：**如果我把 200 个微服务的 OpenAPI 文档直接丢给 `openapi-to-mcp` 生成配置、全挂到 Higress 上，Context 爆炸就自动解决了吗？**

并没有。

默认 `rest` 模式下，配置里写多少个 Tool，Higress 就在 `tools/list` 里老老实实吐多少个 Tool 的 JSON Schema。一股脑全塞过去，模型照样要吞几万 Tokens 的工具定义，选错接口的概率还是很高。

在网关层往下做，通常有三条路可以把工具数量收住：

1. **按业务域拆路由，再配合 `x-envoy-allow-mcp-tools` 裁剪**
   最省事也最稳的办法是别把全公司接口全塞进同一个 `/mcp` 端点。在路由层按域拆成 `/mcp/order`、`/mcp/crm`、`/mcp/ops`，再结合 `allowTools` 和动态请求头把单次会话放给模型的工具压在 **15~25 个以内**。思路和上一篇聊到的“精选高频意图”一样，只是从写代码变成了配路由。
2. **统一聚合 + 语义检索与重排（Embedding + Rerank）**
   如果工具总数真到了几百上千、靠手工拆路由兜不住，Higress 生态里的做法是在统一聚合层里叠两阶段检索：先用 Embedding 模型对工具描述建向量索引做粗筛，请求进来后再按用户意图过一遍 Rerank 模型，只挑出 Top-N 个最相关的工具放进上下文。等于给工具发现单独搭了一套 RAG 流水线。
3. **混搭：Higress 做入口网关 + Spring AI “3 元工具”做后端聚合**
   如果不想在网关侧再养 Embedding 和 Rerank 模型的推理链路，又希望覆盖长尾接口，可以把两篇文章的做法拼着用：用 Higress 的 `mcp-proxy` 模式接管外部流量（认证、限流、审计、Streamable HTTP 兼容全交给网关），后端挂的还是上一篇那种只暴露 3 个元工具的 Java 聚合服务。这样网关不用操心语义检索，Java 服务也不用再重复造鉴权和流控轮子。

---

## 四、 架构选型对比：Spring AI 轻网关 vs. Higress AI 网关

把两套方案放在同一张表里比对，各自的定位其实非常清楚：

| 对比维度 | Spring AI 自研轻网关（“3 元工具”模式） | Higress AI 网关（`mcp-server` 插件） |
| :--- | :--- | :--- |
| **所处分层** | 应用层聚合服务（独立微服务） | 基础设施层流量网关（Envoy + Istio + Wasm） |
| **多语言后端支持** | 弱（通常倾向 Java 生态内服务发现与契约） | 强（语言无关，任何 REST/OpenAPI 均可零代码托管） |
| **上下文控制手段** | `search` + `get_schema` + `invoke` 按需加载 | 按路由拆分 + `x-envoy-allow-mcp-tools` + 响应模板裁剪（超大规模可叠语义优选） |
| **响应裁剪与重排** | 需编写 Java JSON 遍历与裁剪代码 | 声明式 `responseTemplate`（Go Template + GJSON），配置热更新 |
| **鉴权 / 限流 / 审计** | 需自行集成 Security、Bucket4j/Redis 与埋点 | 网关原生内置（JWT、OAuth2、RBAC、限流、Prometheus） |
| **复杂多步编排** | 强（可在 Java 里自由组合多次下游调用、聚合数据） | 弱（`rest` 模式偏单接口直转，不适合复杂状态流编排） |
| **高危写操作硬防护** | 强（可写 `dryRun` + Redis 一次性 `confirmToken` 强校验） | 弱（偏协议透传，复杂前置风控/状态机校验不适合放进 Wasm） |
| **运维复杂度** | 低（普通 Spring Boot Jar 包即可起） | 中高（需维护 Envoy 控制面/配置与有状态场景下的 Redis） |

看下来，两套东西各自顺手的场景其实差得挺远：

- **什么时候直接用 Higress？**
  团队里 Python、Go、Java 服务都有，存量接口大多是**只读查询或轻量操作**，又想尽快给 Dify、Cursor 或内部 Agent 平台配一个带鉴权、限流、审计的 MCP 入口，直接上 Higress 会省事很多，没必要专门养一个胶水服务。
- **什么时候必须保留应用层聚合服务（Spring AI / 自研）？**
  一旦涉及**跨多个微服务的组合编排**（比如“查订单 → 补查物流轨迹 → 关联售后单状态”揉成一个工具），或者涉及改价、退款、停机这类**带业务风控和二次确认状态机**的写操作，把逻辑硬塞进网关 YAML 模板里很难测也很难调。这些核心能力留在业务服务里写强类型代码，前面用 Higress `mcp-proxy` 套一层网关治理，会稳妥得多。

---

## 五、 推向生产前，先避开四个常见坑

1. **别拿没清洗过的 Swagger 一把梭导入**
   大部分存量 OpenAPI 文档都是写给前端联调看的，`summary` 常写着“查询详情”“获取列表”这种缺上下文的字眼。直接拿 `openapi-to-mcp` 转完交给模型，模型照样选晕。上线前必须人工筛一遍，合并高频意图、重写面向模型的 `description` 和参数示例，再用 `responseTemplate` 把嵌套冗余字段裁掉。
2. **区分“只读直转”和“高危写操作”**
   `rest` 模式零代码直转最适合暴露查询类接口。改资金、改库存或改生产配置的接口，哪怕配了 `allowTools`，也不适合只靠网关模板直接敞给模型调。这类接口最好收敛到有前置状态校验和人工确认流的应用服务里，再通过 `mcp-proxy` 暴露出去。
3. **入口处必须清洗内部控制请求头**
   Higress 用 `x-envoy-allow-mcp-tools` 这类内部 Header 控制动态工具白名单。在网关最外层策略里，一定要把外部客户端带进来的同名 Header 清空，只允许内部前置鉴权插件在验签后写入，免得被客户端伪造请求头越权。
4. **按客户端兼容范围决定要不要上 Redis**
   如果接入方全是支持无状态 Streamable HTTP 的现代客户端，优先走无状态模式，网关可以直接水平扩缩，省掉一层 Redis 运维；只有必须兼容老客户端的 `GET /sse` 长连接或有状态 `Mcp-Session-Id` 时，再把高可用 Redis 集群和长连接超时参数配齐。

---

## 结语

两篇写下来，脉络反而更简单了：上一篇解决的是接口太多时怎么不撑爆上下文，这一篇看的 Higress 解决的则是协议转换、凭证隔离和流量治理这些杂活由谁来扛。

简单查询和存量接口交给网关配置直接转，跨服务编排和高危写操作留在业务代码里，中间靠 `mcp-proxy` 接起来，各自管好自己那一摊事就够了。
