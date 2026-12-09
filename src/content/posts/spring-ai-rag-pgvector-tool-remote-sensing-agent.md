---
title: "Spring AI + PGVector + Tool Calling 实战：遥感数据平台业务智能体设计与落地"
description: "记录基于 Spring AI 2.x、PGVector 与 Tool Calling 为遥感数据服务平台接入业务智能体的设计与踩坑复盘：采用独立 Java 21 服务解耦存量 Java 8 业务主干，通过 ToolContext 传递鉴权上下文实现订单查询、按用户保存的 AOI 检索归档景并旁路导出 KML，以及用知识库工具化解决 RAG 与 Tool Calling 互相干扰的问题。"
publishDate: 2026-12-09
tags: ["Spring AI", "RAG", "PGVector", "Tool Calling", "遥感GIS", "Java", "架构设计"]
readTime: "约 16 分钟"
series:
  name: "遥感与分布式系统架构实战"
  order: 3
---

## 引言

在商业遥感数据服务平台的日常使用中，有三类高频但比较琐碎的操作经常占用业务方和值班研发的时间：

1. **查订单进度**：平台订单分为归档订单（`ARCHIVE`）、点编程订单（`TASKING`）、镶嵌订单（`EMBED`）和面编程订单（`AREA_TASKING`），从审核、生产到交付一共有 10 种状态。客户经常需要在后台翻找某个订单号或标签，确认当前卡在审核中、处理中还是部分交付；
2. **按保存的 AOI 导景 KML**：业务人员在系统里存了不少常用感兴趣区域（AOI，例如矿区、农田、港口边界）。每次做项目复盘或给客户出范围图，都要手工选定 AOI、填时间段、云量上限和侧摆角，查出历史归档景之后，再把景边界和元数据导出成 KML 放到 Google Earth 或 QGIS 里核验；
3. **查操作说明与报错原因**：遥感下单的业务规则比较多，比如进入处理中的订单为什么不能取消、上传的 Shapefile 为什么校验不过、为什么提示小于卫星最小下单面积或不同传感器影像不能一起下单。客服和开发经常要反复翻代码和文档回答同一批问题。

这类场景比较适合引入一个同时具备**业务工具调用（Tool Calling）**和**文档检索（RAG）**能力的智能体入口。但把 Spring AI 接到存量遥感系统里，实际落地时会遇到几个绕不开的约束：

* 存量业务服务（订单、归档、AOI、影像分发）运行在 Java 8 + Spring Boot 2.7 + jOOQ + PostGIS 上，而 Spring AI 2.x 依赖 Java 21 和 Spring Boot 4.x；
* 查订单和查用户 AOI 都带强租户隔离，一旦把 `userId` 作为工具参数暴露给模型，很容易被提示词注入越权查询他人数据；
* 用户保存的 AOI 多边形可能有上万个顶点，一次查出的几百景卫星数据生成的 KML 文件也可能有几 MB，直接放进大模型上下文会撑爆 Token 限制；
* 在 RAG 与 Tool Calling 共存时，如果继续沿用每次提问都前置查向量库的固定流水线，问订单或导 KML 时也会拉出一堆无关的帮助文档切片，既拖慢响应，又会干扰模型输出。

继前两篇[瓦片代理网关](/post/gis-tile-proxy-gateway-architecture/)和[千万级归档影像元数据分表与两阶段空间检索](/post/remote-sensing-metadata-sharding-postgis/)之后，本文记录我们基于 Spring AI 2.x、PGVector 与 Tool Calling 设计这套遥感业务智能体的结构取舍、核心实现和联调踩坑过程。

---

## 一、 整体结构：独立 Java 21 智能体服务 + PostgreSQL 双扩展复用

存量 `rssc-server` 承担了核心订单、归档检索与任务规划流量，且底层依赖大量 Java 8 与 Spring Boot 2.7 生态组件。为了引入 AI 能力去把整套主干升级到 Java 21，回归范围太大，得不偿失。

因此我们没有动原有业务服务的运行时，而是拆分出一个独立的边缘服务 `rssc-ai-agent`（Java 21 + Spring Boot 4.2 + Spring AI 2.1）：对外经由网关提供 SSE 流式对话与导出文件下载接口，对内通过受控的内部 REST 接口复用 `rssc-server` 既有的订单、AOI 与归档查询逻辑。向量存储侧直接复用团队现有运维的 PostgreSQL，在独立库或 Schema 下开启 `pgvector` 扩展，不再额外部署 Milvus 或 Qdrant。

```text
                           +---------------------------+
                           |   Web 控制台 / 对话页面    |
                           | (Fetch ReadableStream SSE)|
                           +-------------+-------------+
                                         | Token
                                         v
                           +---------------------------+
                           |     API Gateway (鉴权)     |
                           +-------------+-------------+
                                         | 透传 userId / Token
                                         v
+---------------------------------------------------------------------------+
|              rssc-ai-agent (Java 21 + Spring Boot 4.x + Spring AI 2.x)    |
|                                                                           |
|  +----------------------+      +---------------------------------------+  |
|  |  ChatClient 流式引擎  | ---> |  ToolContext (注入 userId / token)    |  |
|  | (SSE + JDBC Memory)  |      +-------------------+-------------------+  |
|  +----------+-----------+                          |                      |
|             |                                      v                      |
|             |               +------------------------------------------+  |
|             |               |            Tool 注册表 (@Tool)            |  |
|             |               +--------------+--------------+------------+  |
|             |               | OrderTools   | AoiKmlTools  | KbTools    |  |
|             |               | (订单查询)    | (AOI与导KML)  | (手册与FAQ)|  |
|             |               +------+-------+------+-------+-----+------+  |
|             v                      |              |             |         |
|   +-------------------+            |              |             v         |
|   |   大语言模型服务    |            |              |    +---------------+ |
|   | (OpenAI 兼容协议)  |            |              |    | 本地 ONNX     | |
|   +-------------------+            |              |    | bge-small-zh  | |
+------------------------------------+--------------+-------------+---------+
                                     | 内部 HTTP    |             | 512d 检索
                                     v              v             v
                    +------------------------------------+  +---------------+
                    |    rssc-server (Java 8 存量主干)    |  | PostgreSQL    |
                    |  /order · /aoi · /archive/search   |  | + PGVector    |
                    |  (grid_id 分区 + PostGIS 精筛)      |  | + ChatMemory  |
                    +-----------------+------------------+  +---------------+
                                      |
                                      v
                    +------------------------------------+
                    |   PostgreSQL + PostGIS (业务主库)   |
                    |   archive.image_metadata (72 分区)  |
                    +------------------------------------+
```

这样拆分之后有几个直接的好处：

1. **业务主干零侵入**：`rssc-server` 原有的 HTTP 与 Kafka 契约保持不变，AI 服务发版、切模型或改提示词不会影响核心下单链路；
2. **Embedding 本地计算**：通过 Spring AI 的 `TransformersEmbeddingModel` 在 JVM 内嵌运行 `BAAI/bge-small-zh-v1.5` ONNX 模型（512 维），平台手册和用户提问的向量化全部在本地完成，不依赖外部 Embedding API，也避免内部文档外发；
3. **基础设施收敛**：PGVector 向量表、Spring AI JDBC 对话记忆表（`spring_ai_chat_memory`）和会话元数据全部落在 PostgreSQL 上，备份和监控沿用现有 PostGIS 数据库的同一套流程。

---

## 二、 PGVector 知识库：操作说明与错误码排障手册

如果直接把旧版 Word 手册原样丢进向量库，召回效果通常不好——文档里大量截图占位符、过长段落以及被切碎的表格，会导致查询时召回残缺上下文。我们在入库前先把语料整理成结构统一的 Markdown 文档，重点覆盖两部分：

1. **系统操作说明**：
   * AOI 管理：点、圆、矩形、多边形的绘制规范，以及 GeoJSON / KML / Shapefile（压缩包需包含 `.shp`、`.dbf`、`.shx`、`.prj`）上传要求；AOI 名称不超过 50 字符，多边形需闭合且无自相交。
   * 归档检索与下单：从选定 AOI、设置时间范围/云量/侧摆角、查看总覆盖率到选择产品处理等级下单的完整步骤，以及按景号直接下单、点编程（`TASKING`）和面编程（`AREA_TASKING`）的适用差异。
   * 影像订阅：按 AOI 周期监测新入库归档影像与邮件通知配置方式。
2. **常见问题与错误码排障**：直接对照 `rssc-server` 里的业务异常定义表，把前端抛出的错误码和英文提示整理成“错误码 + 触发条件 + 处理办法”的结构化条目：

| 业务错误码 | 常见报错提示 | 原因与处理办法 |
| :--- | :--- | :--- |
| `3005` | `AOI area over maximum area size limit` | 单个 AOI 面积超过平台上限，需按区域拆分为多个子 AOI 后分批检索或下单 |
| `3006` | `The order can only be cancelled in auditing state` | 仅处于 `AUDITTING(11)` 审核中状态的订单允许用户自助取消；进入 `PROCESSING(21)` 生产处理后已锁定上游排程，需联系运营介入 |
| `3007` | `The uploaded geofile is invalid` | 上传的矢量文件格式损坏、Shapefile 缺少投影文件（`.prj`）、坐标系非 WGS84（EPSG:4326）或存在多边形自相交 |
| `3008` | `The name of AOI should not be longer than 50 characters` | AOI 文件名或自定义名称超过 50 个字符，缩短名称后重新提交 |
| `4151` / `4155` / `4156` | 卫星最小下单面积 / 最小宽高 / 面积范围不满足 | 不同商业卫星对最小起订面积与最小边长有硬性限制，需适当外扩 AOI 范围或更换卫星 |
| `4154` | 同一 AOI 订阅时间段冲突 | 同一 AOI 在重叠时间段内不支持重复建立订阅，需修改或停用已有订阅 |
| `4157` | 超出组织最大信用额度 | 组织累计订单金额触及授信上限，需联系商务调整额度或结清历史账单 |
| `4158` | 不同传感器类型的影像不能合并下单 | 光学与 SAR 等不同传感器处理管线独立，需拆分为多个订单分别提交 |
| `4159` / `3012` | 所选产品类型不支持对应处理等级（如不支持 L3） | 当前卫星或产品类型未开放该级别加工，需切换为支持的处理等级 |

### 切片策略与离线 Embedding 装配

切片时没有采用按固定 Token 数硬切，而是使用按中文语义层级递减的递归切片（优先按 `##`/`###` 标题切分，其次按段落 `\n\n`、中文句号 `。` 和换行符切分，并保留少量滑动重叠），尽量保证单条错误码的“报错现象”和“处理办法”落在同一个切片里。每个切片写入 PGVector 时附带 `doc_id`、`doc_name`、`category` 和 `enabled` 元数据，方便后续按文档上下架或按分类过滤。

向量库配置使用 512 维余弦距离与 HNSW 索引，同时关闭远程 Embedding 自动装配：

```yaml
spring:
  threads:
    virtual:
      enabled: true
  ai:
    model:
      chat: openai
      embedding: none  # 关闭远程 Embedding 自动装配，改由本地 ONNX 模型加载
    vectorstore:
      pgvector:
        index-type: HNSW
        distance-type: COSINE_DISTANCE
        dimensions: 512
        initialize-schema: true
    chat:
      memory:
        repository:
          jdbc:
            initialize-schema: always
```

本地 ONNX 模型通过独立的 `EmbeddingConfig` 显式初始化，服务离线也能正常启动：

```java
// EmbeddingConfig.java
@Configuration
public class EmbeddingConfig {

    @Bean
    public EmbeddingModel embeddingModel(AppProperties props) throws Exception {
        Path modelDir = Path.of(props.getStorage().getModelDir()).toAbsolutePath().normalize();
        TransformersEmbeddingModel model = new TransformersEmbeddingModel();
        model.setModelResource(new FileSystemResource(modelDir.resolve("model.onnx")));
        model.setTokenizerResource(new FileSystemResource(modelDir.resolve("tokenizer.json")));
        model.setTokenizerOptions(Map.of("padding", "true", "truncation", "true"));
        model.afterPropertiesSet();
        return model;
    }
}
```

---

## 三、 业务 Tool Calling 实现：查订单与按 AOI 导景 KML

在 Spring AI 2.x 里，给普通 Spring Bean 的方法加上 `@Tool` 和 `@ToolParam` 注解，框架就会自动生成对应的 JSON Schema，并在对话流中接管工具调用循环。

不过接入真实业务接口前，我们先定了三条实现约束：

1. **鉴权参数不进 Schema**：`userId`、用户 Token 不能声明为 `@ToolParam`，统一由服务端从登录态解析后塞进 Spring AI 的 `ToolContext`，由框架透传给工具方法；
2. **大几何与 KML 文件不进模型上下文**：AOI 的坐标数组和生成的 KML XML 正文都只在服务端流转，工具返回给模型的仅是 ID、名称、统计摘要和受控下载链接；
3. **模糊匹配先澄清再执行**：用户口头说“把我的矿区 AOI 导出上半年的景”时，如果名下有多条名称包含“矿区”的 AOI，先让模型列出来请用户确认，避免盲猜导出错区域。

### 1. 订单查询工具（`OrderTools`）

订单查询对应平台里的 `GET /order`（按订单号、标签、状态分页）和 `GET /order/{id}`（单笔详情）。工具层把它们拆成 `query_user_orders` 和 `get_order_detail` 两个方法：

```java
// OrderTools.java
@Component
public class OrderTools {

    private final RsscInternalClient rsscClient;

    public OrderTools(RsscInternalClient rsscClient) {
        this.rsscClient = rsscClient;
    }

    @Tool(
        name = "query_user_orders",
        description = "查询当前登录用户的遥感影像订单列表。支持按订单号模糊匹配、订单标签、订单状态筛选。"
                    + "状态枚举：AUDITTING(审核中)、REJECTED(已拒绝)、PROCESSING(处理中)、"
                    + "PROCESS_FAILED(处理失败)、DELIVERING(交付中)、DELIVERED(已交付)、"
                    + "DELIVER_FAILED(交付失败)、PARTIAL_DELIVERED(部分交付)、"
                    + "USER_CANCEL(用户取消)、SYSTEM_CANCEL(系统取消)。"
    )
    public OrderPageSummary queryUserOrders(
            @ToolParam(description = "订单号，可选，支持精确或前缀匹配", required = false) String orderNumber,
            @ToolParam(description = "订单自定义标签关键词，可选", required = false) String tag,
            @ToolParam(description = "状态枚举名列表，如 [\"AUDITTING\", \"PROCESSING\"]，可选", required = false) List<String> statuses,
            @ToolParam(description = "返回条数上限，默认 10，最大 20", required = false) Integer limit,
            ToolContext toolContext) {

        String userToken = requireUserToken(toolContext);
        int safeLimit = (limit == null || limit <= 0) ? 10 : Math.min(limit, 20);
        List<Integer> statusCodes = mapStatusCodes(statuses);

        return rsscClient.listOrders(userToken, orderNumber, tag, statusCodes, safeLimit);
    }

    @Tool(
        name = "get_order_detail",
        description = "根据订单 ID 获取单笔遥感订单详情，包含订单类型（归档/点编程/面编程/镶嵌）、"
                    + "关联 AOI 名称、当前状态、失败原因及是否允许自助取消。"
    )
    public OrderDetailSummary getOrderDetail(
            @ToolParam(description = "订单主键 ID（可先通过 query_user_orders 获取）") Integer orderId,
            ToolContext toolContext) {

        String userToken = requireUserToken(toolContext);
        return rsscClient.getOrderDetail(userToken, orderId);
    }

    private String requireUserToken(ToolContext toolContext) {
        Object token = toolContext != null ? toolContext.getContext().get("userToken") : null;
        if (token == null || token.toString().isBlank()) {
            throw new IllegalStateException("缺少当前用户登录上下文，拒绝执行业务查询");
        }
        return token.toString();
    }
}
```

这里没有把 `rssc-server` 原有的 `OrderDetailInfo` 直接透传给大模型。原始详情 DTO 里挂了完整的 `AOIInfo` 经纬度数组和不少给前端渲染用的冗余字段，直接序列化会白白吃掉大量 Token。工具层专门做了一层裁剪，只保留订单号、订单类型、中文状态、下单时间、AOI 名称与面积，再附带一个后端算好的 `cancellable` 布尔字段（`status == AUDITTING(11)` 时为 `true`），让模型判断能否取消时直接读状态，不用自己猜。

### 2. 按保存的 AOI 检索指定时间段景并导出 KML（`AoiSceneKmlTools`）

比如用户发来一句：「帮我把保存的“华北矿区-A”在 2026-01-01 到 2026-06-30 之间、云量不超过 15% 的归档景导成 KML」。

整个执行过程分成两步：先查用户保存的 AOI 拿到精确 `aoiId`，再由后端拿 `aoiId` 去查完整几何、跑归档景检索、拼 KML 并落盘。

```text
用户: "把华北矿区-A 2026上半年云量<=15%的景导成KML"
  │
  ├─► [Tool 1] list_saved_aois(keyword="华北矿区-A", toolContext)
  │     └── 返回轻量摘要: [{aoiId: 1082, name: "华北矿区-A", geomType: "POLYGON", areaKm2: 142.6}]
  │     └── 若命中多条候选 AOI，模型先向用户确认具体哪一条
  │
  └─► [Tool 2] export_aoi_scenes_kml(aoiId=1082, startDate="2026-01-01", endDate="2026-06-30", maxCloudCover=15)
        ├── 1. 服务端凭 userToken 校验 aoiId=1082 归属当前用户，取出完整 AOIInfo 几何
        ├── 2. 调 rssc-server /archive/search (走 grid_id 72 分区粗筛 + PostGIS geom 精筛 + JTS 覆盖率)
        ├── 3. 将目标 AOI 与命中景边界、属性写入 KML 2.2 文档
        ├── 4. 写入临时文件存储 (绑定 userId，30 分钟过期)，生成 exportId
        └── 5. 返回统计摘要 + 前 5 景预览 + 下载地址 (/api/agent/exports/{exportId}/download)
```

工具类的核心实现如下：

```java
// AoiSceneKmlTools.java
@Component
public class AoiSceneKmlTools {

    private static final int MAX_EXPORT_SCENES = 500;

    private final RsscInternalClient rsscClient;
    private final SceneKmlBuilder kmlBuilder;
    private final ExportArtifactStore artifactStore;

    public AoiSceneKmlTools(
            RsscInternalClient rsscClient,
            SceneKmlBuilder kmlBuilder,
            ExportArtifactStore artifactStore) {
        this.rsscClient = rsscClient;
        this.kmlBuilder = kmlBuilder;
        this.artifactStore = artifactStore;
    }

    @Tool(
        name = "list_saved_aois",
        description = "查询当前用户已保存的 AOI（感兴趣区域）列表，返回每个 AOI 的 ID、名称、几何类型与面积。"
                    + "当用户只提到 AOI 名称未提供 aoiId 时，必须先调用此工具获取准确的 aoiId。"
    )
    public List<AoiSummary> listSavedAois(
            @ToolParam(description = "AOI 名称关键词，可选；为空时返回用户最近的 AOI 列表", required = false) String keyword,
            ToolContext toolContext) {

        String userToken = requireUserToken(toolContext);
        return rsscClient.listUserAois(userToken, keyword);
    }

    @Tool(
        name = "export_aoi_scenes_kml",
        description = "根据用户保存的 aoiId 检索指定时间范围内的归档卫星景，将命中的景边界与元数据"
                    + "导出为标准 KML 2.2 文件，返回统计摘要与下载链接。如果用户未说明时间范围，"
                    + "请先向用户确认起止日期，不要随意假设。"
    )
    public KmlExportSummary exportAoiScenesKml(
            @ToolParam(description = "用户保存的 AOI 主键 ID（通过 list_saved_aois 获取）") Integer aoiId,
            @ToolParam(description = "拍摄开始日期，格式 YYYY-MM-DD，例如 2026-01-01") String startDate,
            @ToolParam(description = "拍摄结束日期，格式 YYYY-MM-DD，例如 2026-06-30") String endDate,
            @ToolParam(description = "最大允许云量百分比（0~100），可选，默认 20", required = false) Integer maxCloudCover,
            @ToolParam(description = "最大侧摆角绝对值（度），可选，默认 30", required = false) Double maxOffNadirAngle,
            @ToolParam(description = "限定卫星 ID 列表，可选；为空则检索全部已授权卫星", required = false) List<Integer> satIds,
            ToolContext toolContext) {

        String userToken = requireUserToken(toolContext);
        Long userId = requireUserId(toolContext);

        // 1. 校验日期格式与跨度，防止大范围扫表
        LocalDate from = LocalDate.parse(startDate);
        LocalDate to = LocalDate.parse(endDate);
        if (to.isBefore(from)) {
            throw new IllegalArgumentException("结束日期不能早于开始日期");
        }
        if (ChronoUnit.DAYS.between(from, to) > 730) {
            throw new IllegalArgumentException("单次导出时间跨度最大支持 2 年，请缩小时间范围后重试");
        }

        // 2. 服务端取回当前用户有权限访问的完整 AOI 几何
        AoiDetail aoi = rsscClient.getAoiDetail(userToken, aoiId);

        // 3. 复用存量归档检索接口（grid_id 分区粗筛 + PostGIS 精筛 + JTS 覆盖率计算）
        int cloudLimit = maxCloudCover == null ? 20 : Math.clamp(maxCloudCover, 0, 100);
        double onaLimit = maxOffNadirAngle == null ? 30.0 : Math.clamp(maxOffNadirAngle, 0.0, 60.0);
        SceneSearchResult searchResult = rsscClient.searchArchiveScenes(
                userToken, aoi, from, to, cloudLimit, onaLimit, satIds, MAX_EXPORT_SCENES);

        if (searchResult.scenes().isEmpty()) {
            return KmlExportSummary.empty(aoi.name(), startDate, endDate, cloudLimit);
        }

        // 4. 生成 KML 2.2 字节流并旁路落盘，绑定 ownerUserId
        byte[] kmlBytes = kmlBuilder.buildSceneCollectionKml(aoi, searchResult.scenes());
        String fileName = sanitizeFileName(aoi.name()) + "_" + startDate + "_" + endDate + ".kml";
        String exportId = artifactStore.save(userId, fileName, kmlBytes, Duration.ofMinutes(30));

        // 5. 只把摘要、前 5 景预览和下载句柄交回大模型
        List<ScenePreview> previews = searchResult.scenes().stream()
                .limit(5)
                .map(s -> new ScenePreview(s.sceneId(), s.satelliteName(), s.imageTime(),
                        s.cloudCover(), s.offNadirAngle(), s.coverageRatio()))
                .toList();

        return new KmlExportSummary(
                aoi.id(),
                aoi.name(),
                startDate + " ~ " + endDate,
                searchResult.totalMatched(),
                searchResult.scenes().size(),
                searchResult.totalMatched() > MAX_EXPORT_SCENES,
                searchResult.mergedCoverageRatio(),
                fileName,
                "/api/agent/exports/" + exportId + "/download",
                "30 分钟内有效",
                previews
        );
    }
}
```

### 3. KML 2.2 输出的几个小细节

原有系统里的 `KMLUtils.writeKmlByDom` 是用来把单个 AOI 转成 KML 随单传给上游的。导出“AOI + 命中景集合”时，为了让文件在 Google Earth 和 QGIS 里打开就能直接比对，我们在 `SceneKmlBuilder` 里做了三处调整：

* 分成两个 `<Folder>`：`Target AOI`（红色边框，高亮用户的目标地块）和 `Matched Archive Scenes`（蓝色边框，每景一个 `<Placemark>`）；
* `<LinearRing><coordinates>` 确保首尾坐标闭合，按 `lng,lat,0` 空格拼接；
* 每景的 `sceneId`、`satellite`、`imageTime`、`cloudCover`、`offNadirAngle`、`coverageRatio` 统一放在**同一个 `<ExtendedData>`** 下的多个 `<Data name="..."><value>...</value></Data>` 里。旧工具代码里曾出现过在循环里每条属性都新建一个 `<ExtendedData>` 的写法，在 Google Earth 里能凑合打开，但在 QGIS 导入属性表时会丢失除第一条外的其余字段。

---

## 四、 联调踩坑复盘：RAG 与 Tool Calling 共存时的四个实际问题

单测跑通并不代表线上体验没问题。把 PGVector RAG、JDBC 对话记忆和业务 Tool 全部挂到同一个 `ChatClient` 上联调后，很快暴露出四个比较典型的问题。

### 1. 前置 `RetrievalAugmentationAdvisor` 导致无关文档“陪跑”

Spring AI 2.x 自带的 `RetrievalAugmentationAdvisor` 用起来很顺手，可以把 `CompressionQueryTransformer`（多轮指代改写）、`VectorStoreDocumentRetriever`（PGVector 检索）和 `ContextualQueryAugmenter`（拼接参考资料模板）串成一条流水线。

但实际联调下来发现，只要把它和业务 Tool 挂在同一个 `ChatClient` 上，就会出现互相干扰：

```text
用户第 2 轮提问: "帮我查一下订单 ORD202611080012 的状态"
  │
  ├─ 1. CompressionQueryTransformer 先调一次 LLM 做检索改写 (+2s)
  ├─ 2. VectorStoreDocumentRetriever 拿改写后的问题去查 PGVector 帮助手册
  │     └── bge-small-zh-v1.5 对无关中文也能算出 0.35~0.42 的余弦相似度
  │     └── 阈值设为 0.35 时，直接误召回 3 条不相关的使用说明切片
  ├─ 3. ContextualQueryAugmenter 把这 3 条无关切片拼进 User Prompt
  ├─ 4. 主模型调 OrderTools 拿到真实订单数据
  └─ 5. 前端底部挂出 3 张莫名其妙的文档引用卡片，回答末尾还补了一句：
        "注：知识库中检索到的资料与本次查询无关，故未采用。"
```

为了解决这个问题，我们放弃了无条件前置检索，把 **PGVector 检索本身也封装成一个 `@Tool`（即 Agentic RAG）**，交由大模型按意图决定是否查询知识库：

```java
// PlatformKnowledgeTools.java
@Component
public class PlatformKnowledgeTools {

    private final VectorStore vectorStore;
    private final SseCitationCollector citationCollector;

    public PlatformKnowledgeTools(VectorStore vectorStore, SseCitationCollector citationCollector) {
        this.vectorStore = vectorStore;
        this.citationCollector = citationCollector;
    }

    @Tool(
        name = "search_platform_docs",
        description = "检索遥感数据服务平台的使用说明、业务规则与常见错误码（如 3005/3006/3007/4151/4157 等）排查手册。"
                    + "仅当用户咨询平台操作方式、业务规则限制或报错原因时调用；纯查订单或导出 KML 时不要调用。"
    )
    public List<DocChunkHit> searchPlatformDocs(
            @ToolParam(description = "提炼后的中文检索问题，例如：处理中状态的订单为何无法取消 3006") String query,
            @ToolParam(description = "返回切片数，默认 4，最大 8", required = false) Integer topK,
            ToolContext toolContext) {

        int k = (topK == null || topK <= 0) ? 4 : Math.min(topK, 8);
        SearchRequest request = SearchRequest.builder()
                .query(query)
                .topK(k)
                .similarityThreshold(0.52) // 针对 bge-small-zh-v1.5 抬高阈值，过滤陪跑切片
                .filterExpression("enabled == true")
                .build();

        List<Document> docs = vectorStore.similaritySearch(request);
        List<DocChunkHit> hits = docs.stream().map(DocChunkHit::from).toList();

        // 仅在真正调用知识库工具且命中结果时，才通过 SSE 推送引用来源卡片
        citationCollector.recordAndEmit(toolContext, hits);
        return hits;
    }
}
```

改为工具化检索后，有三个明显的改善：
* 纯查订单或导 KML 时不再触发多余的改写 LLM 调用和向量库查询，端到端耗时下降明显，页面也不会挂出无关文档引用；
* 遇到复合问题（比如“订单 1024 为什么点不了取消？”）时，模型可以先调 `get_order_detail(1024)` 确认它已经进入 `PROCESSING(21)`，再调 `search_platform_docs` 查错误码 `3006` 的说明，把实时数据和平台规则拼在一起回答；
* 多轮指代消解直接交给主模型在生成 `query` 参数时完成，少了一次独立的 `CompressionQueryTransformer` 往返。

### 2. 流式编排、网关 SSE 缓冲与工具执行态提示

在 `ChatClient` 中把对话记忆、三组工具和 `ToolContext` 组装在一起的方式如下：

```java
ChatClient dynamicClient = ChatClient.builder(chatModel).build();

OpenAiChatOptions.Builder optionsBuilder = OpenAiChatOptions.builder()
        .model(modelName)
        .temperature(temperature);

Flux<String> tokenStream = dynamicClient.prompt()
        .options(optionsBuilder)
        .system(systemPrompt)
        .advisors(MessageChatMemoryAdvisor.builder(chatMemory).order(0).build())
        .advisors(spec -> spec.param(ChatMemory.CONVERSATION_ID, sessionId.toString()))
        .tools(orderTools, aoiSceneKmlTools, platformKnowledgeTools)
        .toolContext(Map.of(
                "userId", currentUser.id(),
                "userToken", currentUser.token(),
                "sseEmitter", emitter
        ))
        .user(userText)
        .stream()
        .content();
```

流式输出上线前有两个地方需要注意：

* **网关 SSE 缓冲与客户端中断**：如果请求要穿过 Spring Cloud Gateway，需要确认未开启全量响应缓冲且能正确感知前端取消，具体排查过程见前文[Spring Cloud Gateway WebMVC SSE 流式中断排查](/post/spring-cloud-gateway-webmvc-sse-stream-abort-rca/)；
* **工具执行期间的空白等待**：调用 `export_aoi_scenes_kml` 时，后端要先跨服务查归档表再写 KML，整个过程可能需要 2~5 秒，这段时间模型尚未输出任何正文 Token。我们在工具入口通过 `toolContext` 里的 `sseEmitter` 先推一条 `event: tool_status` 事件（如“正在检索华北矿区-A 的归档景并生成 KML…”），前端就能及时切出进度提示，避免用户以为连接卡死。

### 3. `JdbcChatMemoryRepository` 过滤 `tool_call` 消息带来的指代断层

开启 JDBC 对话记忆后，每次触发工具调用时后端日志都会出现一条 `WARN`：

```text
WARN o.s.a.c.m.r.j.JdbcChatMemoryRepository : JdbcChatMemoryRepository does not support tool call messages. Some messages were filtered out for conversation: ...
```

原因是 `JdbcChatMemoryRepository` 只持久化 `USER` 和 `ASSISTANT` 的纯文本消息，中间的 `tool_call` 和 `tool_response` 帧会被过滤掉。这在多轮追问时会留下一个小坑：

* 第 1 轮用户问“我保存了哪些矿区 AOI”，工具返回了 `aoiId=1082` 和 `aoiId=1095`；
* 如果助手回复给用户的文本里只写了名称“华北矿区-A、华北矿区-B”，没把 ID 写出来；
* 第 2 轮用户接着说“把第一个导出今年上半年的景 KML”，模型从历史记忆里看不到上一轮的工具返回体，要么重新再查一遍 AOI 列表，要么直接编一个不存在的 `aoiId`。

处理方式也比较直接：在 System Prompt 里加上一条约定——展示订单列表或 AOI 列表时，在自然语言里一并带上关键业务 ID（例如“华北矿区-A（AOI ID: 1082）”或订单号 `ORD202611080012`）。这样即使工具调用帧没入库，下一轮对话依然能从纯文本记忆里准确拿到 ID。

### 4. 导出 KML 的下载鉴权与容量护栏

旁路生成的 KML 文件包含用户的地块范围和筛选结果，不能做成仅凭随机 UUID 就能公开下载的静态链接：

* **归属校验**：`/api/agent/exports/{exportId}/download` 同样走登录 Token 校验，比对当前请求用户与产物的 `ownerUserId`，不一致直接返回 `403`；
* **定时清理**：产物记录 30 分钟有效期，配合定时清理任务或对象存储生命周期策略回收临时文件，防止容器磁盘被高频导出写满；
* **数量与时间上限**：服务端强制限制单次时间跨度不超过 2 年、单次最多导出 500 景。超出上限时把 `truncated=true` 返回给模型，由模型如实转告用户按时间倒序截断了最新 500 景，并提示收紧云量或缩小时间窗口。

---

## 五、 总结

回顾整套设计，核心权衡主要落在下面几个点上：

| 关键问题 | 常规直觉做法 | 本文落地选择 | 原因 |
| :--- | :--- | :--- | :--- |
| **Java 8 主干接入 Spring AI 2.x** | 升级整个存量业务工程到 Java 21 | 拆出独立 `rssc-ai-agent` 边缘服务，内部 HTTP 调用 `rssc-server` | 隔离版本与依赖冲突，不扰动存量下单与归档主链路 |
| **向量库与 Embedding 选型** | 新建独立向量数据库 + 调用外部 Embedding API | 复用 PostgreSQL 开启 `pgvector` + 本地 ONNX `bge-small-zh-v1.5` | 运维技术栈与 PostGIS 同构，零外发、无额外中间件负担 |
| **RAG 与业务 Tool 协同** | 挂载 `RetrievalAugmentationAdvisor` 每次强制前置检索 | 将 PGVector 检索封装为 `search_platform_docs` Tool（Agentic RAG） | 消除问订单/导 KML 时的低分误召回切片，减少多余 LLM 改写开销 |
| **多租户鉴权** | 把 `userId` 放进 `@ToolParam` 提示模型传入 | 通过 `ToolContext` 从服务端登录态隐式注入 | 防止提示词注入篡改入参造成跨租户越权查询 |
| **AOI 几何与 KML 传输** | 工具直接收发完整坐标数组与 KML XML 字符串 | 模型侧只流转 `aoiId`、统计摘要与鉴权下载链接 | 避免万级顶点多边形和 MB 级 KML 撑爆上下文窗口 |

后续如果要把能力从只读查询延伸到“通过对话直接取消审核中订单”或“新建 AOI 影像订阅”等写操作，只需在对应方法上打开 Spring AI 2.1 的 `@Tool(requiresConfirmation = true)`，在真正落库前把关键参数推给前端做一次人工二次确认即可。在边界清晰、鉴权与大对象旁路都立住的前提下，再往里追加新的业务工具就会顺畅很多。
