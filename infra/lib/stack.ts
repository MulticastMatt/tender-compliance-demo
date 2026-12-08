import * as path from "path";
import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as rds from "aws-cdk-lib/aws-rds";
import * as s3 from "aws-cdk-lib/aws-s3";

/**
 * A small, demo-sized deployment:
 *
 *   Internet -> ALB -> /api/*  -> API service (FastAPI, Fargate) -> RDS Postgres + pgvector
 *                   -> /*      -> Web service (Next.js, Fargate)    -> S3 (originals)
 *                                                                    -> Bedrock (Claude, Titan)
 *                                                                    -> Textract (scans)
 *
 * Cost choices: no NAT gateway (tasks run in public subnets behind security groups),
 * one small RDS instance, one task per service. Destroy the stack when you are not using it.
 */
export class TenderComplianceStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const vpc = new ec2.Vpc(this, "Vpc", {
      maxAzs: 2,
      natGateways: 0,
      subnetConfiguration: [
        { name: "public", subnetType: ec2.SubnetType.PUBLIC },
        { name: "db", subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      ],
    });

    const bucket = new s3.Bucket(this, "Documents", {
      encryption: s3.BucketEncryption.KMS_MANAGED,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      autoDeleteObjects: true,
    });

    const dbSg = new ec2.SecurityGroup(this, "DbSg", { vpc, description: "Postgres" });
    const db = new rds.DatabaseInstance(this, "Db", {
      engine: rds.DatabaseInstanceEngine.postgres({ version: rds.PostgresEngineVersion.VER_16 }),
      instanceType: ec2.InstanceType.of(ec2.InstanceClass.T4G, ec2.InstanceSize.MICRO),
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_ISOLATED },
      securityGroups: [dbSg],
      databaseName: "tcd",
      credentials: rds.Credentials.fromGeneratedSecret("tcd"),
      allocatedStorage: 20,
      storageEncrypted: true,
      backupRetention: cdk.Duration.days(1),
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      deletionProtection: false,
    });

    const cluster = new ecs.Cluster(this, "Cluster", { vpc });
    const albSg = new ec2.SecurityGroup(this, "AlbSg", { vpc, description: "Load balancer" });
    albSg.addIngressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(80), "HTTP");
    const alb = new elbv2.ApplicationLoadBalancer(this, "Alb", {
      vpc,
      internetFacing: true,
      securityGroup: albSg,
      idleTimeout: cdk.Duration.minutes(10), // compliance runs are synchronous in this demo
    });
    const listener = alb.addListener("Http", { port: 80, open: false });

    // ---- API service -------------------------------------------------------
    const apiTask = new ecs.FargateTaskDefinition(this, "ApiTask", { cpu: 1024, memoryLimitMiB: 2048 });
    apiTask.addContainer("api", {
      image: ecs.ContainerImage.fromAsset(path.join(__dirname, "../../backend")),
      portMappings: [{ containerPort: 8000 }],
      logging: ecs.LogDrivers.awsLogs({ streamPrefix: "api", logRetention: logs.RetentionDays.ONE_WEEK }),
      environment: {
        LLM_PROVIDER: "bedrock",
        AWS_REGION: this.region,
        S3_BUCKET: bucket.bucketName,
        INIT_SCHEMA: "true",
        USE_TEXTRACT: "true",
        DB_NAME: "tcd",
        CORS_ORIGINS: "*",
      },
      secrets: {
        DB_HOST: ecs.Secret.fromSecretsManager(db.secret!, "host"),
        DB_PORT: ecs.Secret.fromSecretsManager(db.secret!, "port"),
        DB_USER: ecs.Secret.fromSecretsManager(db.secret!, "username"),
        DB_PASSWORD: ecs.Secret.fromSecretsManager(db.secret!, "password"),
      },
    });
    bucket.grantReadWrite(apiTask.taskRole);
    apiTask.taskRole.addToPrincipalPolicy(
      new iam.PolicyStatement({
        // Claude via the Bedrock Messages endpoint and Titan embeddings. Narrow this to specific
        // model ARNs once you know which models you use.
        actions: ["bedrock:*"],
        resources: ["*"],
      }),
    );
    apiTask.taskRole.addToPrincipalPolicy(
      new iam.PolicyStatement({ actions: ["textract:DetectDocumentText"], resources: ["*"] }),
    );

    const apiSg = new ec2.SecurityGroup(this, "ApiSg", { vpc });
    apiSg.addIngressRule(albSg, ec2.Port.tcp(8000), "From load balancer");
    dbSg.addIngressRule(apiSg, ec2.Port.tcp(5432), "From API");
    const apiService = new ecs.FargateService(this, "ApiService", {
      cluster,
      taskDefinition: apiTask,
      desiredCount: 1,
      minHealthyPercent: 100,
      assignPublicIp: true, // no NAT gateway: outbound calls to Bedrock, S3, Textract go direct
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      securityGroups: [apiSg],
    });

    // ---- Web service -------------------------------------------------------
    const webTask = new ecs.FargateTaskDefinition(this, "WebTask", { cpu: 256, memoryLimitMiB: 512 });
    webTask.addContainer("web", {
      image: ecs.ContainerImage.fromAsset(path.join(__dirname, "../../web")),
      portMappings: [{ containerPort: 3000 }],
      logging: ecs.LogDrivers.awsLogs({ streamPrefix: "web", logRetention: logs.RetentionDays.ONE_WEEK }),
      environment: { HOSTNAME: "0.0.0.0", PORT: "3000" },
    });
    const webSg = new ec2.SecurityGroup(this, "WebSg", { vpc });
    webSg.addIngressRule(albSg, ec2.Port.tcp(3000), "From load balancer");
    const webService = new ecs.FargateService(this, "WebService", {
      cluster,
      taskDefinition: webTask,
      desiredCount: 1,
      minHealthyPercent: 100,
      assignPublicIp: true,
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      securityGroups: [webSg],
    });

    // ---- Routing -----------------------------------------------------------
    listener.addTargets("Web", {
      port: 3000,
      protocol: elbv2.ApplicationProtocol.HTTP,
      targets: [webService],
      healthCheck: { path: "/" },
    });
    listener.addTargets("Api", {
      port: 8000,
      protocol: elbv2.ApplicationProtocol.HTTP,
      targets: [apiService],
      priority: 10,
      conditions: [elbv2.ListenerCondition.pathPatterns(["/api/*"])],
      healthCheck: { path: "/api/health" },
    });

    new cdk.CfnOutput(this, "Url", { value: `http://${alb.loadBalancerDnsName}` });
    new cdk.CfnOutput(this, "Bucket", { value: bucket.bucketName });
  }
}
