export type TopicMotif = 'diamond' | 'circle' | 'square' | 'ring' | 'triangle' | 'frame';

export interface Topic {
  slug: string;
  name: string;
  subtitle: string;
  description: string;
  keywords: string[];
  pigmentVar: string;
  motif: TopicMotif;
  postSlugs: string[];
}

export const TOPICS: Topic[] = [
  {
    slug: 'java-distributed',
    name: 'Java 中间件与微服务治理',
    subtitle: 'Java Middleware & Distributed Systems',
    description: '从零剖析与手写 Java 分布式基础组件：涵盖 small-rpc 微内核架构、SPI 扩展与熔断/限流/降级/背压治理闭环，手写 simple-seata 分布式事务 AT 模式与防脏写机制，以及纯 JTS 的 jOOQ 空间扩展库实践。',
    keywords: ['Netty / RPC', 'Seata AT', 'SPI 微内核'],
    pigmentVar: 'var(--pigment-java)',
    motif: 'diamond',
    postSlugs: [
      'small-rpc-v3-governance',
      'small-rpc-intro',
      'simple-seata-at-mode',
      'jooq-postgis-intro',
    ],
  },
  {
    slug: 'ai-agent-engineering',
    name: 'AI 工程化与智能体实战',
    subtitle: 'AI Engineering & Agents',
    description: '涵盖工业级 AI 辅助研发体系与业务智能体落地实践：从双轨 SDD 规范驱动、TDD 机器裁判、多智能体并发流水线与代码质量防线，到基于 Spring AI、PGVector 与 Tool Calling 构建生产级业务智能体。',
    keywords: ['双轨 SDD / TDD', 'Spring AI', 'RAG / Tool Calling'],
    pigmentVar: 'var(--pigment-ai)',
    motif: 'circle',
    postSlugs: [
      'higress-mcp-gateway-architecture-and-comparison',
      'mcp-large-api-design-thinking-and-spring-demo',
      'spring-ai-rag-pgvector-tool-remote-sensing-agent',
      'black-box-ai-programming-engineering-mindset',
      'claude-code-multi-agent-worktree',
      'ai-code-review-delivery-pipeline',
      'ai-coding-era-engineer-survival',
      'agent-programming-language-benchmark',
      'agent-programming-sdd-tdd',
    ],
  },
  {
    slug: 'troubleshooting-opensource',
    name: '故障排查与开源源码实战',
    subtitle: 'Troubleshooting & Open Source',
    description: '生产级深度 RCA 复盘与主流开源社区贡献记录：剖析 Spring Cloud Gateway 流式异常与 Forwarded Host 冲突、GeoServer 16G OOM、@RefreshScope 定时任务重入，以及 OpenObserve 与 Glogcenter 源码修复。',
    keywords: ['JVM / OOM', 'Spring Cloud Gateway', '源码 RCA'],
    pigmentVar: 'var(--pigment-rca)',
    motif: 'square',
    postSlugs: [
      'spring-cloud-gateway-webmvc-sse-stream-abort-rca',
      'spring-cloud-gateway-forwarded-host-lost-rca',
      'geoserver-16g-oom-postmortem',
      'refreshscope-scheduled-duplicate-rca',
      'openobserve-three-prs',
      'glogcenter-two-prs',
    ],
  },
  {
    slug: 'gis-spatial',
    name: '遥感 GIS 与空间计算架构',
    subtitle: 'GIS & Spatial Computing',
    description: '深入遥感数据服务与空间计算生产实战：涵盖千万级影像元数据分表与网格粗筛、高并发 GIS 瓦片代理网关、GeoServer 集群 OOM 治理、Spring AI 遥感业务智能体，以及 jOOQ + PostGIS 类型安全空间映射。',
    keywords: ['PostgreSQL / PostGIS', 'jOOQ / JTS', 'GeoServer'],
    pigmentVar: 'var(--pigment-gis)',
    motif: 'ring',
    postSlugs: [
      'spring-ai-rag-pgvector-tool-remote-sensing-agent',
      'gis-tile-proxy-gateway-architecture',
      'remote-sensing-metadata-sharding-postgis',
      'geoserver-16g-oom-postmortem',
      'jooq-postgis-intro',
    ],
  },
  {
    slug: 'cloud-native-delivery',
    name: '云原生与研发基建交付',
    subtitle: 'Cloud-Native & DevEx Delivery',
    description: '聚焦中小团队高性价比基础设施与现代工程交付闭环：涵盖生产级 K3s 资源池化与 Helm CI/CD 迁移、AI 时代全流程质量门禁、Maven Central 最新规范发布，以及 macOS 工程化终端环境治理。',
    keywords: ['K3s / Helm', 'GitLab CI', '研发基建'],
    pigmentVar: 'var(--pigment-cloud)',
    motif: 'triangle',
    postSlugs: [
      'tiny2fa-offline-mv3-extension-engineering',
      'docker-to-k3s-cicd-migration',
      'macos-terminal-iterm2-ohmyzsh-evolution',
      'ai-code-review-delivery-pipeline',
      'maven-central-publish-guide',
    ],
  },
  {
    slug: 'fintech-risk-architecture',
    name: '金融风控与信贷中台架构',
    subtitle: 'FinTech Risk & Credit Architecture',
    description: '深度拆解金融级实时风控与信贷中台生产架构：涵盖三方征信插件化网关与分布式限流、多内核决策引擎（MVEL/JsonLogic/JPMML）、放款资金路由与对账补偿，以及基于 Apache Calcite 的实时特征计算平台。',
    keywords: ['Apache Calcite', 'MVEL / JPMML', '放款路由与对账'],
    pigmentVar: 'var(--pigment-fintech)',
    motif: 'frame',
    postSlugs: [
      'credit-risk-cube-calcite-feature-engine',
      'credit-fund-loan-routing-settlement-architecture',
      'credit-risk-engine-multi-kernel-architecture',
      'credit-thirdparty-gateway-architecture',
    ],
  },
];
