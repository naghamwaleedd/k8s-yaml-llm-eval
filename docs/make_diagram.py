#!/usr/bin/env python3
"""Generate docs/architecture.drawio (editable in draw.io) and docs/architecture.svg/.png (preview)
from ONE spec that mirrors cloudformation/stack.yaml. If you change the stack, change SPEC and re-run:

    python docs/make_diagram.py
"""
from __future__ import annotations

import html
import math
import subprocess
from pathlib import Path

OUT = Path(__file__).parent

# ---- containers: id, label, x, y, w, h, style key
GROUPS = [
    ("cloud", "AWS Cloud", 150, 20, 1340, 990, "cloud"),
    ("region", "Region: eu-north-1", 170, 60, 1300, 930, "region"),
    ("vpc", "VPC  10.0.0.0/16", 190, 100, 920, 770, "vpc"),
    ("azA", "Availability Zone A", 210, 140, 360, 710, "az"),
    ("azB", "Availability Zone B", 730, 140, 360, 710, "az"),
    ("pub1", "Public subnet 1: 10.0.0.0/24", 225, 180, 330, 150, "public"),
    ("pub2", "Public subnet 2: 10.0.2.0/24", 745, 180, 330, 150, "public"),
    ("priv1", "Private subnet 1: 10.0.1.0/24", 225, 380, 330, 440, "private"),
    ("priv2", "Private subnet 2: 10.0.3.0/24", 745, 380, 330, 440, "private"),
    ("asg", "Auto Scaling group (min 2, max 4) - launch template", 240, 430, 820, 170, "asg"),
    ("albsg", "SG: ALB", 590, 168, 130, 150, "sg"),
    ("websgA", "SG: web (8000 from ALB only)", 255, 465, 270, 120, "sg"),
    ("websgB", "SG: web (8000 from ALB only)", 775, 465, 270, 120, "sg"),
    ("runsg", "SG: runner (no inbound)", 255, 640, 270, 150, "sg"),
]

# ---- icons: id, label, x, y, kind, label side (b = below, r = right)  (all 56x56)
ICONS = [
    ("users", "Users / graders\n(HTTP :80)", 40, 200, "users", "b"),
    ("team", "Team members\n(IAM users + MFA)", 40, 650, "users", "t"),
    ("igw", "Internet gateway", 640, 72, "igw", "t"),
    ("nat", "NAT gateway\n(+ Elastic IP)", 270, 225, "nat", "r"),
    ("alb", "Application\nLoad Balancer", 627, 200, "alb", "b"),
    ("webA", "Web instance\nt3.small, EBS 20 GiB", 300, 485, "ec2", "b"),
    ("webB", "Web instance\nt3.small, EBS 20 GiB", 820, 485, "ec2", "b"),
    ("runner", "Experiment runner\nm7i-flex.large, EBS 30 GiB\nDocker + 2x kind", 300, 660, "ec2", "b"),
    ("s3ep", "S3 gateway\nendpoint", 1082, 660, "endpoint", "b"),
    ("bedrock", "Amazon Bedrock\nConverse + Titan embeddings", 1180, 130, "bedrock", "b"),
    ("s3", "Amazon S3\nraw/processed/results\nBPA+versioning+SSE", 1180, 300, "s3", "b"),
    ("lambda", "Lambda\nsummarize-results", 1360, 300, "lambda", "b"),
    ("cw", "CloudWatch\nLogs, dashboard,\nalarms, metrics", 1180, 485, "cw", "b"),
    ("sns", "SNS\nalarm topic", 1360, 485, "sns", "b"),
    ("iam", "IAM roles / instance\nprofiles (web, runner,\nlambda) - no access keys", 1180, 670, "iam", "b"),
    ("ssm", "Systems Manager\nSession Manager", 330, 895, "ssm", "r"),
]

# ---- edges: id, src, dst, label, points (absolute; first = start, last = end)
EDGES = [
    ("e1", "users", "igw", "1  HTTP :80", [(68, 200), (68, 122), (640, 122)]),
    ("e2", "igw", "alb", "2", [(668, 128), (668, 200)]),
    ("e3a", "alb", "websgA", "3  :8000", [(655, 318), (655, 525), (525, 525)]),
    ("e3b", "alb", "websgB", "", [(655, 525), (775, 525)]),
    ("e4", "priv1", "nat", "4  0.0.0.0/0 to NAT", [(255, 380), (255, 253), (270, 253)]),
    ("e5", "igw", "bedrock", "5  HTTPS egress (NAT + IGW) to Bedrock", [(696, 114), (1140, 114), (1140, 158), (1180, 158)]),
    ("e6", "runner", "s3ep", "6  S3 (private path)", [(356, 688), (1082, 688)]),
    ("e7", "s3ep", "s3", "7", [(1138, 688), (1146, 688), (1146, 328), (1180, 328)]),
    ("e8", "s3", "lambda", "8  S3 event", [(1236, 328), (1360, 328)]),
    ("e9", "websgB", "cw", "9  logs + metrics", [(1045, 513), (1180, 513)]),
    ("e10", "cw", "sns", "10  alarm", [(1236, 513), (1360, 513)]),
    ("e11", "team", "ssm", "11  SSM session", [(68, 706), (68, 923), (330, 923)]),
    ("e12", "ssm", "runsg", "12", [(358, 895), (358, 790)]),
]

NOTES = [
    "Web tier + runner call S3, Bedrock and CloudWatch with",
    "instance-profile roles. S3 goes through the gateway endpoint;",
    "Bedrock goes through the NAT gateway. SSH is not opened.",
]

# ---- styles (draw.io AWS4 library)
GROUP_STYLE = {
    "cloud": "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_aws_cloud_alt;strokeColor=#232F3E;fillColor=none;verticalAlign=top;align=left;spacingLeft=30;fontColor=#232F3E;dashed=0;",
    "region": "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_region;strokeColor=#147EBA;fillColor=none;verticalAlign=top;align=left;spacingLeft=30;fontColor=#147EBA;dashed=1;",
    "vpc": "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_vpc;strokeColor=#248814;fillColor=none;verticalAlign=top;align=left;spacingLeft=30;fontColor=#AAB7B8;dashed=0;",
    "az": "fillColor=none;strokeColor=#147EBA;dashed=1;verticalAlign=top;fontStyle=0;fontColor=#147EBA;",
    "public": "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_security_group;grStroke=0;strokeColor=#248814;fillColor=#E9F3E6;verticalAlign=top;align=left;spacingLeft=30;fontColor=#248814;dashed=0;",
    "private": "shape=mxgraph.aws4.group;grIcon=mxgraph.aws4.group_security_group;grStroke=0;strokeColor=#147EBA;fillColor=#E6F2F8;verticalAlign=top;align=left;spacingLeft=30;fontColor=#147EBA;dashed=0;",
    "asg": "shape=mxgraph.aws4.groupCenter;grIcon=mxgraph.aws4.group_auto_scaling_group;grStroke=1;strokeColor=#D86613;fillColor=none;verticalAlign=top;align=center;fontColor=#D86613;dashed=1;spacingTop=25;",
    "sg": "fillColor=none;strokeColor=#DD3522;dashed=0;verticalAlign=top;fontColor=#DD3522;fontSize=10;",
}
# kind: (resIcon, fill colour)
ICON = {
    "users": ("mxgraph.aws4.users", "#232F3E"),
    "igw": ("mxgraph.aws4.internet_gateway", "#8C4FFF"),
    "nat": ("mxgraph.aws4.nat_gateway", "#8C4FFF"),
    "alb": ("mxgraph.aws4.elastic_load_balancing", "#8C4FFF"),
    "ec2": ("mxgraph.aws4.ec2", "#ED7100"),
    "endpoint": ("mxgraph.aws4.endpoints", "#8C4FFF"),
    "s3": ("mxgraph.aws4.s3", "#7AA116"),
    "lambda": ("mxgraph.aws4.lambda", "#ED7100"),
    "bedrock": ("mxgraph.aws4.bedrock", "#01A88D"),
    "cw": ("mxgraph.aws4.cloudwatch_2", "#E7157B"),
    "sns": ("mxgraph.aws4.sns", "#E7157B"),
    "iam": ("mxgraph.aws4.identity_and_access_management", "#DD344C"),
    "ssm": ("mxgraph.aws4.systems_manager", "#E7157B"),
}
SVG_GROUP = {  # fill, stroke, dash, text colour
    "cloud": ("none", "#232F3E", "", "#232F3E"), "region": ("none", "#147EBA", "6,4", "#147EBA"),
    "vpc": ("none", "#248814", "", "#248814"), "az": ("none", "#147EBA", "6,4", "#147EBA"),
    "public": ("#E9F3E6", "#248814", "", "#248814"), "private": ("#E6F2F8", "#147EBA", "", "#147EBA"),
    "asg": ("none", "#D86613", "6,4", "#D86613"), "sg": ("none", "#DD3522", "", "#DD3522"),
}
ICON_SIZE = 56


def center(box):
    x, y, w, h = box
    return x + w / 2, y + h / 2


def boxes():
    b = {g[0]: (g[2], g[3], g[4], g[5]) for g in GROUPS}
    b.update({i[0]: (i[2], i[3], ICON_SIZE, ICON_SIZE) for i in ICONS})
    return b


def drawio() -> str:
    b = boxes()
    cells = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for gid, label, x, y, w, h, st in GROUPS:
        cells.append(
            f'<mxCell id="{gid}" value="{html.escape(label)}" style="{GROUP_STYLE[st]}html=1;fontSize=12;" '
            f'vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    for iid, label, x, y, kind, side in ICONS:
        res, fill = ICON[kind]
        pos = {"r": "labelPosition=right;verticalLabelPosition=middle;align=left;verticalAlign=middle;",
               "t": "verticalLabelPosition=top;verticalAlign=bottom;align=center;"}.get(side, "verticalLabelPosition=bottom;verticalAlign=top;align=center;")
        style = ("sketch=0;outlineConnect=0;fontColor=#232F3E;gradientColor=none;"
                 f"fillColor={fill};strokeColor=#ffffff;dashed=0;{pos}"
                 f"html=1;fontSize=11;fontStyle=0;aspect=fixed;shape=mxgraph.aws4.resourceIcon;resIcon={res};")
        cells.append(
            f'<mxCell id="{iid}" value="{html.escape(label).replace(chr(10), "&lt;br&gt;")}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{ICON_SIZE}" height="{ICON_SIZE}" as="geometry"/></mxCell>')
    for n, line in enumerate(NOTES):
        cells.append(
            f'<mxCell id="note{n}" value="{html.escape(line)}" style="text;html=1;align=left;verticalAlign=middle;fontSize=10;fontColor=#545B64;" '
            f'vertex="1" parent="1"><mxGeometry x="1180" y="{820 + 16 * n}" width="280" height="16" as="geometry"/></mxCell>')
    for eid, s_, d_, label, pts in EDGES:
        def frac(pt, key):
            x, y, w, h = b[key]
            return min(1, max(0, (pt[0] - x) / w)), min(1, max(0, (pt[1] - y) / h))
        ex, ey = frac(pts[0], s_)
        nx, ny = frac(pts[-1], d_)
        style = ("edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=classic;strokeColor=#545B64;strokeWidth=2;"
                 "fontSize=10;fontColor=#232F3E;labelBackgroundColor=#FFFFFF;"
                 f"exitX={ex:.3f};exitY={ey:.3f};exitDx=0;exitDy=0;entryX={nx:.3f};entryY={ny:.3f};entryDx=0;entryDy=0;")
        way = "".join(f'<mxPoint x="{x}" y="{y}"/>' for x, y in pts[1:-1])
        arr = f'<Array as="points">{way}</Array>' if way else ""
        cells.append(
            f'<mxCell id="{eid}" value="{html.escape(label)}" style="{style}" edge="1" parent="1" source="{s_}" target="{d_}">'
            f'<mxGeometry relative="1" as="geometry">{arr}</mxGeometry></mxCell>')
    body = "\n        ".join(cells)
    return (f'<mxfile host="app.diagrams.net"><diagram name="Architecture" id="arch">'
            f'<mxGraphModel dx="1500" dy="900" grid="1" gridSize="10" page="1" pageWidth="1600" pageHeight="1060">'
            f'<root>\n        {body}\n      </root></mxGraphModel></diagram></mxfile>')


def _clip(box, tx, ty):
    """Point on the box boundary toward (tx, ty)."""
    cx, cy = center(box)
    dx, dy = tx - cx, ty - cy
    if dx == dy == 0:
        return cx, cy
    x, y, w, h = box
    sx = (w / 2) / abs(dx) if dx else math.inf
    sy = (h / 2) / abs(dy) if dy else math.inf
    s = min(sx, sy)
    return cx + dx * s, cy + dy * s


def svg() -> str:
    W, H = 1520, 1030
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="Arial, Helvetica, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
         '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
         '<path d="M0,0 L10,5 L0,10 z" fill="#545B64"/></marker></defs>']
    for gid, label, x, y, w, h, st in GROUPS:
        fill, stroke, dash, tc = SVG_GROUP[st]
        d = f' stroke-dasharray="{dash}"' if dash else ""
        o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{d}/>')
        size = 10 if st == "sg" else 13
        anchor, tx = ("middle", x + w / 2) if st in ("asg", "sg", "az") else ("start", x + 12)
        o.append(f'<text x="{tx}" y="{y + 18}" font-size="{size}" fill="{tc}" text-anchor="{anchor}">{html.escape(label)}</text>')
    for iid, label, x, y, kind, side in ICONS:
        _, fill = ICON[kind]
        o.append(f'<rect x="{x}" y="{y}" width="{ICON_SIZE}" height="{ICON_SIZE}" rx="6" fill="{fill}"/>')
        short = {"users": "USR", "igw": "IGW", "nat": "NAT", "alb": "ALB", "ec2": "EC2", "endpoint": "VPCE", "s3": "S3",
                 "lambda": "\u03bb", "bedrock": "BDK", "cw": "CW", "sns": "SNS", "iam": "IAM", "ssm": "SSM"}[kind]
        o.append(f'<text x="{x + 28}" y="{y + 34}" font-size="14" font-weight="bold" fill="#fff" text-anchor="middle">{short}</text>')
        for i, line in enumerate(label.split("\n")):
            if side == "r":
                o.append(f'<text x="{x + 66}" y="{y + 32 + 13 * (i - (len(label.split(chr(10))) - 1) / 2)}" font-size="11" fill="#232F3E">{html.escape(line)}</text>')
            elif side == "t":
                n_ = len(label.split(chr(10)))
                o.append(f'<text x="{x + 28}" y="{y - 8 - 13 * (n_ - 1 - i)}" font-size="11" fill="#232F3E" text-anchor="middle">{html.escape(line)}</text>')
            else:
                o.append(f'<text x="{x + 28}" y="{y + 72 + 13 * i}" font-size="11" fill="#232F3E" text-anchor="middle">{html.escape(line)}</text>')
    for n, line in enumerate(NOTES):
        o.append(f'<text x="1180" y="{832 + 16 * n}" font-size="10" fill="#545B64">{html.escape(line)}</text>')
    for eid, s_, d_, label, pts in EDGES:
        path = " ".join(f"{x},{y}" for x, y in pts)
        o.append(f'<polyline points="{path}" fill="none" stroke="#545B64" stroke-width="2" marker-end="url(#a)"/>')
        if label:
            segs = list(zip(pts, pts[1:]))
            (ax, ay), (bx, by) = max(segs, key=lambda sg: abs(sg[0][0] - sg[1][0]) + abs(sg[0][1] - sg[1][1]))
            mx, my = (ax + bx) / 2, (ay + by) / 2
            w = 5.8 * len(label) + 8
            o.append(f'<rect x="{mx - w / 2:.0f}" y="{my - 9:.0f}" width="{w:.0f}" height="16" fill="#fff"/>')
            o.append(f'<text x="{mx:.0f}" y="{my + 3:.0f}" font-size="10" fill="#232F3E" text-anchor="middle">{html.escape(label)}</text>')
    o.append("</svg>")
    return "\n".join(o)


if __name__ == "__main__":
    (OUT / "architecture.drawio").write_text(drawio())
    (OUT / "architecture.svg").write_text(svg())
    subprocess.run(["rsvg-convert", "-w", "2400", str(OUT / "architecture.svg"), "-o", str(OUT / "architecture.png")], check=True)
    print("wrote architecture.drawio, .svg, .png")
