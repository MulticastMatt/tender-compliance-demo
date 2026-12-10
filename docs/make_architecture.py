"""Draws docs/architecture.svg with the AWS icons bundled in the `diagrams` package.

pip install diagrams, then: python docs/make_architecture.py
Render a PNG by opening the SVG in a browser (or Playwright) at 2x.
"""
import base64, html, os
import diagrams
R=os.path.join(os.path.dirname(diagrams.__file__), "..", "resources", "aws") + "/"
def icon(p):
    return "data:image/png;base64,"+base64.b64encode(open(R+p,"rb").read()).decode()
I={k:icon(v) for k,v in dict(
 users="general/users.png", igw="network/internet-gateway.png", alb="network/elb-application-load-balancer.png",
 fargate="compute/fargate.png", ecs="compute/elastic-container-service.png", rds="database/rds-postgresql-instance.png",
 bedrock="ml/bedrock.png", textract="ml/textract.png", s3="storage/simple-storage-service-s3-bucket.png",
 secrets="security/secrets-manager.png", logs="management/cloudwatch-logs.png", cloud="general/general.png").items()}
W,H=1790,1090
o=[]
F="font-family:'Helvetica Neue',Helvetica,Arial,sans-serif"
def t(x,y,s,size=14,w=400,fill="#232F3E",anchor="start",italic=False):
    o.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{w}" fill="{fill}" text-anchor="{anchor}" style="{F}{";font-style:italic" if italic else ""}">{html.escape(s)}</text>')
def box(x,y,w,h,stroke,fill="none",dash=None,label=None,lcolor=None,ic=None,rx=0):
    d=f' stroke-dasharray="{dash}"' if dash else ""
    o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="2"{d}/>')
    if label:
        lx=x+10
        if ic:
            o.append(f'<rect x="{x}" y="{y}" width="30" height="30" fill="{stroke}"/>')
            o.append(f'<image href="{ic}" x="{x+3}" y="{y+3}" width="24" height="24"/>'); lx=x+40
        t(lx,y+21,label,14,600,lcolor or stroke)
def node(key,cx,cy,title,lines=(),size=64,side="below"):
    o.append(f'<image href="{I[key]}" x="{cx-size/2}" y="{cy-size/2}" width="{size}" height="{size}"/>')
    if side=="below":
        t(cx,cy+size/2+18,title,14,700,anchor="middle")
        for i,l in enumerate(lines): t(cx,cy+size/2+36+i*17,l,12.5,400,"#545B64","middle")
    else:
        t(cx+size/2+14,cy-6,title,15,700)
        for i,l in enumerate(lines): t(cx+size/2+14,cy+13+i*17,l,12.5,400,"#545B64")
def arrow(pts,label=None,lx=None,ly=None,color="#232F3E",both=False,dash=None,anchor="middle"):
    p=" ".join(f"{x},{y}" for x,y in pts)
    d=f' stroke-dasharray="{dash}"' if dash else ""
    ms=' marker-start="url(#ah)"' if both else ""
    o.append(f'<polyline points="{p}" fill="none" stroke="{color}" stroke-width="2"{d} marker-end="url(#ah)"{ms}/>')
    if label:
        for i,line in enumerate(label.split("\n")):
            o.append(f'<text x="{lx}" y="{ly+i*15}" font-size="12.5" fill="#232F3E" text-anchor="{anchor}" style="{F}" paint-order="stroke" stroke="#fff" stroke-width="5">{html.escape(line)}</text>')

o.append(f'<rect width="{W}" height="{H}" fill="#fff"/>')
t(40,46,"Tender Compliance Demonstration: AWS architecture",24,700)
t(40,72,"One CDK stack (infra/lib/stack.ts). Demo-sized: one task per service, no NAT gateway, one small database.",14,400,"#545B64")

# Users
node("users",100,420,"Tender engineer",["Browser"],size=70)

# AWS cloud + region
box(200,100,1560,720,"#232F3E",label="AWS Cloud",ic=I["cloud"])
box(225,145,1510,655,"#00A4A6",dash="6 4",label="Region: us-west-2",lcolor="#00A4A6")
# VPC
box(250,190,880,590,"#8C4FFF",label="VPC (2 Availability Zones)",lcolor="#8C4FFF")
node("igw",250,420,"",size=52)
o.append(f'<rect x="212" y="450" width="76" height="32" fill="#fff"/>'); t(250,463,"Internet",12.5,600,anchor="middle"); t(250,478,"gateway",12.5,600,anchor="middle")
# public subnets
box(330,235,780,345,"#7AA116",fill="#F2F6E8",label="Public subnets",lcolor="#5E7D11")
node("alb",430,420,"Application",["Load Balancer","HTTP :80"],size=64)
box(580,275,505,285,"#ED7100",fill="#FFF6ED",dash="6 4",label="Amazon ECS cluster (Fargate)",lcolor="#ED7100")
node("fargate",650,350,"Web service",["Next.js review UI","0.25 vCPU, 512 MB"],side="right")
node("fargate",650,480,"API service",["FastAPI: parse, retrieve, check","1 vCPU, 2 GB"],side="right")
# isolated subnets
box(330,605,780,155,"#00A4A6",fill="#E6F6F7",label="Isolated subnets (no internet route)",lcolor="#00797B")
node("rds",650,690,"Amazon RDS for PostgreSQL 16",["t4g.micro, encrypted","pgvector + full text + graph edges"],side="right")

# right column services (inside region, outside VPC)
RX=1345
node("bedrock",RX,240,"Amazon Bedrock",["Claude Opus 5.5: extract, check, letters, Q&A","Titan Text Embeddings v2"],side="right")
node("textract",RX,365,"Amazon Textract",["Text from scanned pages"],side="right")
node("s3",RX,480,"Amazon S3",["Original PDFs, SSE-KMS, no public access"],side="right")
node("secrets",RX,595,"AWS Secrets Manager",["Generated DB credentials"],side="right")
node("logs",RX,710,"Amazon CloudWatch Logs",["API and web logs, 1 week"],side="right")

# arrows
arrow([(140,420),(222,420)],"HTTP",181,410)
arrow([(278,420),(396,420)])
arrow([(462,410),(530,410),(530,350),(616,350)],"/*",545,342,anchor="start")
arrow([(462,430),(530,430),(530,480),(616,480)],"/api/*",540,500,anchor="start")
# API -> RDS
arrow([(650,514),(650,654)],"SQL :5432",660,590,anchor="start")
# bus from API to right column
BX=1170
arrow([(650,448),(650,415),(BX,415),(BX,240),(RX-34,240)],"InvokeModel",1180,230,anchor="start")
arrow([(BX,365),(RX-34,365)],"DetectDocumentText",1180,355,anchor="start")
arrow([(BX,415),(BX,480),(RX-34,480)],"Get / Put",1180,470,anchor="start")
arrow([(RX-34,595),(BX,595),(BX,500)],"Task secrets",1180,585,anchor="start",dash="5 4")
arrow([(1085,520),(1140,520),(1140,710),(RX-34,710)],"awslogs",1180,700,anchor="start",dash="5 4")
o.append(f'<circle cx="{BX}" cy="415" r="4" fill="#232F3E"/>')

# pipeline strip
PY=850
t(200,PY,"Inside the API: the model reads and locates, code computes, humans decide",17,700)
steps=[("Ingest","pdfplumber or Textract;","clauses, tables, pages"),
("Index","Titan embeddings + tsvector;","revision and reference edges"),
("Retrieve","hybrid search (RRF) on the","current revision only"),
("Check","Claude returns a verdict","citing one passage"),
("Compute","code converts units and","tests the bounds"),
("Review","engineer corrects; letters,","bid comparison, Ask the tender")]
bw,gap=222,24; x0=200
for i,(a,b,c) in enumerate(steps):
    x=x0+i*(bw+gap)
    col="#ED7100" if a=="Check" else ("#00A4A6" if a in("Compute","Retrieve","Index","Ingest") else "#8C4FFF")
    o.append(f'<rect x="{x}" y="{PY+18}" width="{bw}" height="92" rx="8" fill="#fff" stroke="{col}" stroke-width="2"/>')
    o.append(f'<rect x="{x}" y="{PY+18}" width="6" height="92" rx="2" fill="{col}"/>')
    t(x+18,PY+46,f"{i+1}. {a}",15,700)
    t(x+18,PY+68,b,12.5,400,"#545B64"); t(x+18,PY+85,c,12.5,400,"#545B64")
    if i<len(steps)-1: arrow([(x+bw+2,PY+64),(x+bw+gap-2,PY+64)])
t(200,PY+140,"Legend:  teal = code (deterministic)   orange = Claude on Bedrock   purple = human in the loop.   A verdict with no citation stays unresolved.",12.5,400,"#545B64")
t(200,PY+162,"Locally the same app runs with Postgres + pgvector on a laptop and LLM_PROVIDER=fake for offline tests; evals in evals/ gate every change.",12.5,400,"#545B64")

svg=f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#232F3E"/></marker></defs>
{"".join(x for x in o if x)}</svg>'''
open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"architecture.svg"),"w").write(svg)
