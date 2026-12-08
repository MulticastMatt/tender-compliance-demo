#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import { TenderComplianceStack } from "../lib/stack";

const app = new cdk.App();
new TenderComplianceStack(app, "TenderComplianceDemo", {
  env: {
    account: process.env.CDK_DEFAULT_ACCOUNT,
    // Pick a region where Claude and Titan embeddings are enabled in your Bedrock console.
    region: process.env.CDK_DEFAULT_REGION ?? "us-west-2",
  },
});
