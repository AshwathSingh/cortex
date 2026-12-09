"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type PointerEvent,
  type RefObject,
} from "react";

import type {
  CommentActivity,
  GraphEdge,
  GraphNode,
  GraphNodeType,
  GraphSelection,
} from "@/lib/api-types";
import { activityIndex, edgeTargetKey } from "@/lib/graph-comment-target";
import { GraphSimulation, type NodeSpec } from "@/lib/graph-layout";

/** Fallbacks keep canvas rendering deterministic when CSS variables are unavailable. */
export const NODE_COLOURS: Record<GraphNodeType, string> = {
  Author: "#78a0ff",
  PullRequest: "#7ddfa0",
  Issue: "#e0a86a",
  // US-09 AC5 and US-08. Deliberately away from the blue/green/amber above so
  // an uploaded document or a chat node is not mistaken for a GitHub item at a
  // glance. US-08 picked #c48fe8 for a channel independently of US-09 picking
  // it for a document; the channel moved to teal when the two came together.
  Document: "#c48fe8",
  DocumentSection: "#9fb0c9",
  Channel: "#5fd4c4",
  Message: "#e894b8",
  // US-13. Coral, away from the amber GitHub issue it is easily confused with.
  JiraIssue: "#f0786a",
};

export type NodeShape =
  | "circle"
  | "square"
  | "diamond"
  | "hexagon"
  | "triangle"
  | "triangle-down"
  | "pentagon";

/**
 * Shape carries the type as well as colour, so the canvas stays readable
 * without relying on colour alone.
 */
export const NODE_SHAPES: Record<GraphNodeType, NodeShape> = {
  Author: "circle",
  PullRequest: "square",
  Issue: "diamond",
  Document: "hexagon",
  DocumentSection: "triangle",
  // US-08 chose hexagon and triangle too, for the same hub-and-leaf reason.
  // Seven types need seven silhouettes, so chat took the two new ones.
  Channel: "pentagon",
  Message: "triangle-down",
  // Same silhouette as a pull request; the colour tells them apart.
  JiraIssue: "square",
};

/**
 * Types that many other nodes hang off, drawn larger and pushed harder apart.
 * A document and a channel are hubs for the same reason an author is: every one
 * of their sections or messages attaches to the one node, so leaf-sized they
 * would disappear under their own edges.
 */
const HUB_TYPES = new Set<string>(["Author", "Document", "Channel"]);

export function isHubType(type: string): boolean {
  return HUB_TYPES.has(type);
}

const FALLBACK_COLOUR = "#a4adbd";
const FALLBACK_SHAPE: NodeShape = "circle";
const AUTHOR_RADIUS = 19;
const LEAF_RADIUS = 11;
const AUTHOR_GROWTH = 1.1;
const AUTHOR_MAX_RADIUS = 30;
const LABEL_FONT = 12;
const LABEL_LINE_HEIGHT = 15;
const RING_WIDTH = 2;
const CORE_RATIO = 0.34;
const HALO_ALPHA = 0.14;
// 0.25x still reads as a shape on a crowded graph and 4x is close enough to
// inspect one node's label; the old 0.5x-2.5x range could not do either.
const MIN_ZOOM = 0.25;
const MAX_ZOOM = 4;
const ZOOM_STEP = 1.2;
const DRAG_THRESHOLD = 3;
const WHEEL_SENSITIVITY = 0.0015;
/**
 * How much of the layout box must stay on screen while panning. Without it the
 * graph can be dragged into blank space and "Reset view" becomes the only way
 * back -- a dead end the user has to discover.
 */
const KEEP_VISIBLE = 96;
/** Clickable halo beyond a node's rim / an edge's line, in screen pixels. */
const NODE_HIT_SLACK = 7;
const EDGE_HIT_SLACK = 8;
/**
 * T-27.4: the comment badge.
 *
 * Unseen is drawn solid and a little larger; already-read is hollow. The
 * difference is shape, not colour, so it survives a colour-blind reader and a
 * greyscale screenshot -- the same rule the node types follow.
 */
const BADGE_RADIUS = 4.4;
const BADGE_UNSEEN_RADIUS = 5.4;
const BADGE_HALO_WIDTH = 2;
/**
 * T-31.1: the warning on a flagged node. A triangle with a stroke for the "!"
 * rather than a dot, so it reads apart from the comment badge in greyscale too,
 * and it sits up and to the *left* of the rim where the comment badge never goes.
 */
const FLAG_SIZE = 6.5;
const NO_HIGHLIGHTS: string[] = [];

type Box = { x1: number; y1: number; x2: number; y2: number };
type Point = { x: number; y: number };
export type GraphViewport = {
  scale: number;
  offsetX: number;
  offsetY: number;
};
export type ConnectionPreview = { source: string; target: string; relationshipType: string };

type GraphCanvasProps = {
  nodes: GraphNode[];
  edges: GraphEdge[];
  highlightedNodeKeys?: string[];
  hideAgentEdges?: boolean;
  connectionPreview?: ConnectionPreview | null;
  height?: number;
  onSelectionChange?: (selection: GraphSelection) => void;
  selection?: GraphSelection;
  /**
   * T-27.4: which nodes and edges carry comments. Deliberately *not* a
   * dependency of the layout effect -- a changing badge must repaint the canvas,
   * never rebuild the simulation (see P-14.1).
   */
  commentActivity?: readonly CommentActivity[];
  /**
   * T-31.1: nodes carrying a flag awaiting review, by node key. Like the
   * comment badges, a change repaints and never rebuilds the layout.
   */
  flagMarkers?: ReadonlyMap<string, unknown>;
  /** Exposes the rendered viewport to the export control. */
  canvasRef?: RefObject<HTMLCanvasElement | null>;
};

type HitNode = { key: string; x: number; y: number; radius: number };
type HitEdge = { edge: GraphEdge; x1: number; y1: number; x2: number; y2: number };
type PanGesture = {
  pointerId: number;
  start: Point;
  offsetX: number;
  offsetY: number;
};

const DEFAULT_VIEWPORT: GraphViewport = { scale: 1, offsetX: 0, offsetY: 0 };

function clampZoom(scale: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, scale));
}

export function zoomViewport(
  viewport: GraphViewport,
  requestedScale: number,
  anchor: Point,
): GraphViewport {
  const scale = clampZoom(requestedScale);
  const ratio = scale / viewport.scale;
  return {
    scale,
    offsetX: anchor.x - (anchor.x - viewport.offsetX) * ratio,
    offsetY: anchor.y - (anchor.y - viewport.offsetY) * ratio,
  };
}

/**
 * Keep part of the layout box inside the viewport. `size` is the canvas in CSS
 * pixels, which is also the box the simulation was built against; a zero size
 * means the canvas has not been measured yet, so there is nothing to clamp to.
 */
export function clampPan(
  viewport: GraphViewport,
  size: { width: number; height: number },
): GraphViewport {
  if (size.width <= 0 || size.height <= 0) return viewport;
  const boxWidth = size.width * viewport.scale;
  const boxHeight = size.height * viewport.scale;
  const keepX = Math.min(KEEP_VISIBLE, boxWidth);
  const keepY = Math.min(KEEP_VISIBLE, boxHeight);
  return {
    scale: viewport.scale,
    offsetX: Math.min(size.width - keepX, Math.max(keepX - boxWidth, viewport.offsetX)),
    offsetY: Math.min(size.height - keepY, Math.max(keepY - boxHeight, viewport.offsetY)),
  };
}

export function graphPointFromCanvas(
  point: Point,
  viewport: GraphViewport,
): Point {
  return {
    x: (point.x - viewport.offsetX) / viewport.scale,
    y: (point.y - viewport.offsetY) / viewport.scale,
  };
}

function canvasSize(canvas: HTMLCanvasElement): { width: number; height: number } {
  const rect = canvas.getBoundingClientRect();
  return {
    width:
      canvas.clientWidth || rect.width || Number.parseFloat(canvas.style.width) || 1,
    height:
      canvas.clientHeight || rect.height || Number.parseFloat(canvas.style.height) || 1,
  };
}

function canvasPoint(
  canvas: HTMLCanvasElement,
  clientX: number,
  clientY: number,
): Point {
  const rect = canvas.getBoundingClientRect();
  const { width, height } = canvasSize(canvas);
  return {
    x: (clientX - rect.left) * (width / (rect.width || width)),
    y: (clientY - rect.top) * (height / (rect.height || height)),
  };
}

/**
 * Hit-test in graph coordinates. `scale` is the viewport's zoom, used to keep
 * the clickable halo a constant size on screen: the hit boxes live in graph
 * space, so without dividing by the zoom the halo shrinks to nothing when
 * zoomed out and swallows neighbouring nodes when zoomed in.
 */
export function hitTestGraph(
  x: number,
  y: number,
  nodes: readonly HitNode[],
  edges: readonly HitEdge[],
  scale = 1,
): GraphSelection {
  const nodeSlack = NODE_HIT_SLACK / scale;
  const edgeSlack = EDGE_HIT_SLACK / scale;

  let nearestNode: HitNode | null = null;
  let nearestNodeDistance = Number.POSITIVE_INFINITY;
  for (const node of nodes) {
    const distance = Math.hypot(x - node.x, y - node.y);
    if (distance <= node.radius + nodeSlack && distance < nearestNodeDistance) {
      nearestNode = node;
      nearestNodeDistance = distance;
    }
  }
  if (nearestNode) return { kind: "node", key: nearestNode.key };

  let nearestEdge: HitEdge | null = null;
  let nearestEdgeDistance = Number.POSITIVE_INFINITY;
  for (const edge of edges) {
    const dx = edge.x2 - edge.x1;
    const dy = edge.y2 - edge.y1;
    const lengthSquared = dx * dx + dy * dy;
    const t = lengthSquared === 0 ? 0 : Math.max(0, Math.min(1,
      ((x - edge.x1) * dx + (y - edge.y1) * dy) / lengthSquared));
    const distance = Math.hypot(x - (edge.x1 + t * dx), y - (edge.y1 + t * dy));
    if (distance <= edgeSlack && distance < nearestEdgeDistance) {
      nearestEdge = edge;
      nearestEdgeDistance = distance;
    }
  }
  return nearestEdge ? { kind: "edge", edge: nearestEdge.edge } : null;
}

export function nodeColour(type: string): string {
  return NODE_COLOURS[type as GraphNodeType] ?? FALLBACK_COLOUR;
}

export function nodeShape(type: string): NodeShape {
  return NODE_SHAPES[type as GraphNodeType] ?? FALLBACK_SHAPE;
}

function cssValue(
  styles: CSSStyleDeclaration | null,
  property: string,
  fallback: string,
): string {
  return styles?.getPropertyValue(property).trim() || fallback;
}

function withAlpha(colour: string, alpha: number): string {
  const hex = colour.trim();
  if (!/^#[0-9a-f]{6}$/i.test(hex)) return hex;
  const value = hex.slice(1);
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function tracePath(
  ctx: CanvasRenderingContext2D,
  shape: NodeShape,
  x: number,
  y: number,
  radius: number,
) {
  ctx.beginPath();
  if (shape === "circle") {
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    return;
  }
  if (shape === "square") {
    const halfExtent = radius * 0.88;
    ctx.rect(
      x - halfExtent,
      y - halfExtent,
      halfExtent * 2,
      halfExtent * 2,
    );
    return;
  }
  if (shape === "hexagon") {
    const hexExtent = radius * 1.08;
    for (let corner = 0; corner < 6; corner += 1) {
      // Start at -90deg so the hexagon sits flat-sided, not point-up, which
      // reads as a distinct silhouette next to the diamond.
      const angle = (Math.PI / 3) * corner - Math.PI / 2;
      const px = x + Math.cos(angle) * hexExtent;
      const py = y + Math.sin(angle) * hexExtent;
      if (corner === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    return;
  }
  if (shape === "triangle" || shape === "triangle-down") {
    // Slightly oversized: a triangle of equal radius looks smaller than a
    // circle because so much of its bounding box is empty.
    const triExtent = radius * 1.3;
    // Pointing down rather than up is a silhouette of its own at this size,
    // which is what keeps a message apart from a document section.
    const flip = shape === "triangle-down" ? -1 : 1;
    ctx.moveTo(x, y - triExtent * flip);
    ctx.lineTo(x + triExtent * 0.92, y + triExtent * 0.62 * flip);
    ctx.lineTo(x - triExtent * 0.92, y + triExtent * 0.62 * flip);
    ctx.closePath();
    return;
  }
  if (shape === "pentagon") {
    const pentExtent = radius * 1.14;
    for (let corner = 0; corner < 5; corner += 1) {
      // Point-up, so it is not read as the flat-sided hexagon beside it.
      const angle = ((Math.PI * 2) / 5) * corner - Math.PI / 2;
      const px = x + Math.cos(angle) * pentExtent;
      const py = y + Math.sin(angle) * pentExtent;
      if (corner === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
    return;
  }
  const diamondExtent = radius * 1.18;
  ctx.moveTo(x, y - diamondExtent);
  ctx.lineTo(x + diamondExtent, y);
  ctx.lineTo(x, y + diamondExtent);
  ctx.lineTo(x - diamondExtent, y);
  ctx.closePath();
}

function overlaps(a: Box, b: Box): boolean {
  return !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2);
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function GraphCanvas({
  nodes,
  edges,
  highlightedNodeKeys = NO_HIGHLIGHTS,
  hideAgentEdges = false,
  connectionPreview = null,
  height = 560,
  onSelectionChange,
  commentActivity,
  flagMarkers,
  canvasRef: exportCanvasRef,
  selection = null,
}: GraphCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const attachCanvas = useCallback((canvas: HTMLCanvasElement | null) => {
    canvasRef.current = canvas;
    if (exportCanvasRef) exportCanvasRef.current = canvas;
  }, [exportCanvasRef]);
  const frameRef = useRef<number | null>(null);
  const hitNodesRef = useRef<HitNode[]>([]);
  const hitEdgesRef = useRef<HitEdge[]>([]);
  const selectionHandlerRef = useRef(onSelectionChange);
  const viewportRef = useRef<GraphViewport>(DEFAULT_VIEWPORT);
  const redrawRef = useRef<(() => void) | null>(null);
  const panRef = useRef<PanGesture | null>(null);
  const didDragRef = useRef(false);
  const presentationRef = useRef({ hideAgentEdges, connectionPreview });
  const activityRef = useRef<Map<string, CommentActivity>>(new Map());
  const flagRef = useRef<ReadonlyMap<string, unknown>>(new Map());
  const hoveredSelectionRef = useRef<GraphSelection>(null);
  const selectedRef = useRef<GraphSelection>(selection);
  const [zoomPercent, setZoomPercent] = useState(100);
  const [isHoveringInteractive, setIsHoveringInteractive] = useState(false);

  useEffect(() => {
    selectionHandlerRef.current = onSelectionChange;
  }, [onSelectionChange]);

  useEffect(() => {
    selectedRef.current = selection;
    redrawRef.current?.();
  }, [selection]);

  useEffect(() => {
    presentationRef.current = { hideAgentEdges, connectionPreview };
    redrawRef.current?.();
  }, [hideAgentEdges, connectionPreview]);

  // A repaint, not a relayout. Badges change as people comment and as the
  // reader opens threads, and rebuilding the simulation for that would move
  // every node -- which is the bug P-14.1 fixed.
  useEffect(() => {
    activityRef.current = activityIndex(commentActivity ?? []);
    redrawRef.current?.();
  }, [commentActivity]);

  useEffect(() => {
    flagRef.current = flagMarkers ?? new Map();
    redrawRef.current?.();
  }, [flagMarkers]);

  useEffect(() => {
    const maybeCanvas = canvasRef.current;
    const maybeParent = maybeCanvas?.parentElement;
    if (!maybeCanvas || !maybeParent) return;
    const canvas: HTMLCanvasElement = maybeCanvas;
    const parent: HTMLElement = maybeParent;

    const maybeContext = canvas.getContext("2d");
    if (!maybeContext) return;
    const ctx: CanvasRenderingContext2D = maybeContext;
    let resizeObserver: ResizeObserver | null = null;
    let disposed = false;

    function cancelFrame() {
      if (frameRef.current !== null && typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(frameRef.current);
      }
      frameRef.current = null;
    }

    function measure() {
      const rect = parent.getBoundingClientRect();
      return {
        width: Math.max(1, Math.round(parent.clientWidth || rect.width || 960)),
        height: Math.max(
          1,
          Math.round(parent.clientHeight || rect.height || height),
        ),
      };
    }

    /**
     * P-14.1: the box the simulation lays out in, measured once per graph.
     *
     * It deliberately does not follow the element. Opening the inspector takes
     * 22rem off the canvas, and rebuilding the simulation against the narrower
     * box re-seeded every node -- so selecting one node rearranged the whole
     * graph underneath the reader, including the node they had just clicked.
     *
     * Positions belong to the data, not to the viewport. The canvas still
     * resizes; only the layout stays put, and panning and zooming cover the
     * difference.
     */
    const layout = measure();

    /** The canvas as it is right now, in CSS px, with its device-pixel scale. */
    const view = {
      width: layout.width,
      height: layout.height,
      scaleX: 1,
      scaleY: 1,
    };

    function sizeCanvas() {
      const { width, height: measuredHeight } = measure();
      const ratio = window.devicePixelRatio || 1;
      const deviceWidth = Math.round(width * ratio);
      const deviceHeight = Math.round(measuredHeight * ratio);
      canvas.width = deviceWidth;
      canvas.height = deviceHeight;
      canvas.style.width = `${width}px`;
      canvas.style.height = `${measuredHeight}px`;
      view.width = width;
      view.height = measuredHeight;
      view.scaleX = deviceWidth / width;
      view.scaleY = deviceHeight / measuredHeight;
    }

    function renderGraph() {
      if (disposed) return;
      cancelFrame();

      sizeCanvas();
      const { width, height: measuredHeight } = layout;
      ctx.setTransform(view.scaleX, 0, 0, view.scaleY, 0, 0);

      const styles = window.getComputedStyle(canvas);
      const resolvedFamily = styles.fontFamily || "system-ui, sans-serif";
      const colours: Record<GraphNodeType, string> = {
        Author: cssValue(styles, "--cortex-graph-author", NODE_COLOURS.Author),
        PullRequest: cssValue(
          styles,
          "--cortex-graph-pull-request",
          NODE_COLOURS.PullRequest,
        ),
        Issue: cssValue(styles, "--cortex-graph-issue", NODE_COLOURS.Issue),
        Document: cssValue(
          styles,
          "--cortex-graph-document",
          NODE_COLOURS.Document,
        ),
        DocumentSection: cssValue(
          styles,
          "--cortex-graph-document-section",
          NODE_COLOURS.DocumentSection,
        ),
        Channel: cssValue(styles, "--cortex-graph-channel", NODE_COLOURS.Channel),
        Message: cssValue(styles, "--cortex-graph-message", NODE_COLOURS.Message),
        JiraIssue: cssValue(
          styles,
          "--cortex-graph-jira-issue",
          NODE_COLOURS.JiraIssue,
        ),
      };
      const edgeColour = cssValue(
        styles,
        "--cortex-graph-edge",
        "rgba(120, 160, 255, 0.22)",
      );
      const hubEdgeColour = cssValue(
        styles,
        "--cortex-graph-edge-hub",
        "rgba(120, 160, 255, 0.38)",
      );
      const agentEdgeColour = cssValue(
        styles,
        "--cortex-graph-edge-agent",
        "rgba(155, 165, 183, 0.25)",
      );
      const badgeColour = cssValue(styles, "--cortex-graph-comment", "#c9a2ff");
      const badgeHalo = cssValue(styles, "--cortex-graph-badge-halo", "#070a0f");
      const flagColour = cssValue(styles, "--cortex-graph-flag", "#f0b45a");
      const labelColour = cssValue(styles, "--cortex-graph-label", "#c7cedd");
      const dimLabelColour = cssValue(
        styles,
        "--cortex-graph-label-dim",
        "#8b94a6",
      );
      const hoverColour = cssValue(
        styles,
        "--cortex-accent-bright",
        "#78a0ff",
      );
      const byKey = new Map(nodes.map((node) => [node.key, node]));
      const highlightedKeys = new Set(highlightedNodeKeys);

      const degree = new Map<string, number>();
      for (const edge of edges) {
        degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
        degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
      }

      const radiusOf = (node: GraphNode): number => {
        if (!isHubType(node.type)) return LEAF_RADIUS;
        return Math.min(
          AUTHOR_MAX_RADIUS,
          AUTHOR_RADIUS + (degree.get(node.key) ?? 0) * AUTHOR_GROWTH,
        );
      };
      const specs: NodeSpec[] = nodes.map((node) => ({
        key: node.key,
        radius: radiusOf(node),
        charge: isHubType(node.type) ? 2.4 : 1,
      }));
      const simulation = new GraphSimulation(specs, edges, {
        width,
        height: measuredHeight,
      });
      const drawOrder = [...simulation.nodes].sort(
        (a, b) => b.radius - a.radius || a.key.localeCompare(b.key),
      );

      function draw() {
        // The live canvas, not the layout box: the two differ as soon as the
        // inspector opens, and clearing the old size leaves a smear.
        ctx.setTransform(view.scaleX, 0, 0, view.scaleY, 0, 0);
        ctx.clearRect(0, 0, view.width, view.height);
        ctx.save();
        const viewport = viewportRef.current;
        const hoveredSelection = hoveredSelectionRef.current;
        const { hideAgentEdges: hideAgents, connectionPreview: preview } = presentationRef.current;
        const focusKeys = new Set(preview ? [preview.source, preview.target] : []);
        const displayedEdges = edges.filter((edge) => !hideAgents || (edge.origin !== "agent" && edge.type !== "AGENT_RELATIONSHIP"));
        ctx.translate(viewport.offsetX, viewport.offsetY);
        ctx.scale(viewport.scale, viewport.scale);

        hitNodesRef.current = simulation.nodes.map(({ key, x, y, radius }) => ({
          key, x, y, radius,
        }));
        hitEdgesRef.current = displayedEdges.flatMap((edge) => {
          const source = simulation.nodeAt(edge.source);
          const target = simulation.nodeAt(edge.target);
          return source && target
            ? [{ edge, x1: source.x, y1: source.y, x2: target.x, y2: target.y }]
            : [];
        });

        for (const edge of displayedEdges) {
          const source = simulation.nodeAt(edge.source);
          const target = simulation.nodeAt(edge.target);
          if (!source || !target) continue;
          const hub = Math.max(source.radius, target.radius) > LEAF_RADIUS;
          const hoveredEdge = hoveredSelection?.kind === "edge"
            && hoveredSelection.edge.source === edge.source
            && hoveredSelection.edge.target === edge.target
            && hoveredSelection.edge.type === edge.type;
          const selected = selectedRef.current;
          const focusedEdge = selected?.kind === "node"
            ? edge.source === selected.key || edge.target === selected.key
            : selected?.kind === "edge" && selected.edge.source === edge.source && selected.edge.target === edge.target && selected.edge.type === edge.type;
          // Keep the overview quiet; reveal local context when an artifact is selected.
          const agent = edge.origin === "agent" || (!edge.origin && edge.type === "AGENT_RELATIONSHIP");
          ctx.globalAlpha = preview ? 0.18 : selected && !focusedEdge && !hoveredEdge ? 0.2 : 1;
          ctx.strokeStyle = hoveredEdge || focusedEdge
            ? withAlpha(hoverColour, 0.7)
            : agent
              ? agentEdgeColour
              : hub
                ? hubEdgeColour
                : edgeColour;
          ctx.lineWidth = hoveredEdge || focusedEdge ? 1.8 : agent ? 0.8 : hub ? 1.4 : 1;
          if (agent) ctx.setLineDash([6, 4]);
          ctx.beginPath();
          ctx.moveTo(source.x, source.y);
          ctx.lineTo(target.x, target.y);
          ctx.stroke();
          if (agent) ctx.setLineDash([]);
        }
        ctx.globalAlpha = 1;
        if (preview) {
          const source = simulation.nodeAt(preview.source);
          const target = simulation.nodeAt(preview.target);
          if (source && target) {
            const angle = Math.atan2(target.y - source.y, target.x - source.x);
            const sx = source.x + Math.cos(angle) * (source.radius + 3);
            const sy = source.y + Math.sin(angle) * (source.radius + 3);
            const tx = target.x - Math.cos(angle) * (target.radius + 5);
            const ty = target.y - Math.sin(angle) * (target.radius + 5);
            ctx.strokeStyle = hoverColour;
            ctx.lineWidth = 2.5;
            ctx.setLineDash([7, 4]);
            ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(tx, ty); ctx.stroke();
            ctx.setLineDash([]);
            if (preview.relationshipType !== "RELATED_TO") {
              ctx.beginPath();
              ctx.moveTo(tx - 9 * Math.cos(angle - Math.PI / 6), ty - 9 * Math.sin(angle - Math.PI / 6));
              ctx.lineTo(tx, ty);
              ctx.lineTo(tx - 9 * Math.cos(angle + Math.PI / 6), ty - 9 * Math.sin(angle + Math.PI / 6));
              ctx.stroke();
            }
          }
        }

        for (let i = drawOrder.length - 1; i >= 0; i -= 1) {
          const placed = drawOrder[i];
          const node = byKey.get(placed.key);
          const colour = node ? colours[node.type] : FALLBACK_COLOUR;
          const shape = nodeShape(node?.type ?? "");
          const selected = selectedRef.current;
          const highlighted = highlightedKeys.has(placed.key) || focusKeys.has(placed.key) || (selected?.kind === "node" && selected.key === placed.key);
          ctx.globalAlpha = preview && !focusKeys.has(placed.key) ? 0.25 : 1;
          const hovered = hoveredSelection?.kind === "node"
            && hoveredSelection.key === placed.key;

          tracePath(ctx, shape, placed.x, placed.y, placed.radius);
          ctx.fillStyle = withAlpha(colour, hovered ? 0.2 : HALO_ALPHA);
          ctx.fill();

          tracePath(ctx, shape, placed.x, placed.y, placed.radius);
          ctx.strokeStyle = colour;
          ctx.lineWidth = hovered ? RING_WIDTH + 0.75 : RING_WIDTH;
          ctx.stroke();

          if (highlighted || hovered) {
            tracePath(
              ctx,
              shape,
              placed.x,
              placed.y,
              placed.radius + (hovered ? 5 : 4),
            );
            ctx.lineWidth = hovered ? 1.75 : 1.25;
            ctx.strokeStyle = withAlpha(colour, hovered ? 0.72 : 0.48);
            ctx.stroke();
          }

          tracePath(
            ctx,
            shape,
            placed.x,
            placed.y,
            Math.max(2.5, placed.radius * CORE_RATIO),
          );
          ctx.fillStyle = colour;
          ctx.fill();
        }

        // T-27.4: comment badges, drawn above every node and edge so one is
        // never hidden under the thing it belongs to.
        ctx.globalAlpha = 1;
        const activity = activityRef.current;
        if (activity.size > 0) {
          const badge = (x: number, y: number, unseen: boolean) => {
            const radius = unseen ? BADGE_UNSEEN_RADIUS : BADGE_RADIUS;
            ctx.beginPath();
            ctx.arc(x, y, radius, 0, Math.PI * 2);
            // The halo goes down first and keeps its outer half, so the badge
            // reads against a node fill or an edge line underneath it.
            ctx.lineWidth = BADGE_HALO_WIDTH;
            ctx.strokeStyle = badgeHalo;
            ctx.stroke();
            if (unseen) {
              ctx.fillStyle = badgeColour;
              ctx.fill();
              return;
            }
            // Already read: a ring rather than a disc.
            ctx.fillStyle = badgeHalo;
            ctx.fill();
            ctx.beginPath();
            ctx.arc(x, y, radius, 0, Math.PI * 2);
            ctx.lineWidth = 1.6;
            ctx.strokeStyle = badgeColour;
            ctx.stroke();
          };

          for (const edge of displayedEdges) {
            if (preview) continue;
            const entry = activity.get(`edge:${edgeTargetKey(edge)}`);
            if (!entry) continue;
            const source = simulation.nodeAt(edge.source);
            const target = simulation.nodeAt(edge.target);
            if (!source || !target) continue;
            badge(
              (source.x + target.x) / 2,
              (source.y + target.y) / 2,
              entry.unseen > 0,
            );
          }

          for (const placed of drawOrder) {
            if (preview && !focusKeys.has(placed.key)) continue;
            const entry = activity.get(`node:${placed.key}`);
            if (!entry) continue;
            // Up and to the right of the rim, where a label never goes.
            const offset = placed.radius * 0.72;
            badge(placed.x + offset, placed.y - offset, entry.unseen > 0);
          }
        }

        // T-31.1: warning triangles on flagged nodes, above every node and
        // edge for the same reason as the comment badges.
        const flagged = flagRef.current;
        if (flagged.size > 0) {
          for (const placed of drawOrder) {
            if (preview && !focusKeys.has(placed.key)) continue;
            if (!flagged.has(placed.key)) continue;
            const offset = placed.radius * 0.72;
            const cx = placed.x - offset;
            const cy = placed.y - offset;
            ctx.beginPath();
            ctx.moveTo(cx, cy - FLAG_SIZE);
            ctx.lineTo(cx + FLAG_SIZE, cy + FLAG_SIZE * 0.75);
            ctx.lineTo(cx - FLAG_SIZE, cy + FLAG_SIZE * 0.75);
            ctx.closePath();
            ctx.lineWidth = BADGE_HALO_WIDTH;
            ctx.strokeStyle = badgeHalo;
            ctx.stroke();
            ctx.fillStyle = flagColour;
            ctx.fill();
            // The "!": a short bar and a dot, in the halo colour.
            ctx.beginPath();
            ctx.moveTo(cx, cy - FLAG_SIZE * 0.42);
            ctx.lineTo(cx, cy + FLAG_SIZE * 0.18);
            ctx.lineWidth = 1.4;
            ctx.strokeStyle = badgeHalo;
            ctx.stroke();
            ctx.beginPath();
            ctx.arc(cx, cy + FLAG_SIZE * 0.48, 0.8, 0, Math.PI * 2);
            ctx.fillStyle = badgeHalo;
            ctx.fill();
          }
        }

        ctx.font = `${LABEL_FONT}px ${resolvedFamily}`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const claimed: Box[] = [];

        for (const placed of drawOrder) {
          if (preview && !focusKeys.has(placed.key)) continue;
          const node = byKey.get(placed.key);
          if (!node) continue;
          const isHub = isHubType(node.type);
          const text = truncate(node.title, isHub ? 22 : 26);
          const textWidth = ctx.measureText(text).width;
          const cx = Math.round(placed.x);
          const top = Math.round(placed.y + placed.radius + 7);
          const box: Box = {
            x1: cx - textWidth / 2 - 3,
            y1: top - 2,
            x2: cx + textWidth / 2 + 3,
            y2: top + LABEL_LINE_HEIGHT,
          };
          if (claimed.some((other) => overlaps(box, other))) continue;
          claimed.push(box);
          const emphasised = focusKeys.has(placed.key) || highlightedKeys.has(placed.key)
            || (hoveredSelection?.kind === "node"
              && hoveredSelection.key === placed.key);
          ctx.fillStyle = isHub || emphasised ? labelColour : dimLabelColour;
          ctx.fillText(text, cx, top);
        }
        ctx.restore();
      }

      redrawRef.current = draw;

      function frame() {
        simulation.tick();
        simulation.clampToBounds();
        draw();
        if (!simulation.settled) {
          frameRef.current = requestAnimationFrame(frame);
        }
      }

      const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      if (reduceMotion || typeof requestAnimationFrame !== "function") {
        simulation.run();
        simulation.clampToBounds();
        draw();
      } else {
        draw();
        frameRef.current = requestAnimationFrame(frame);
      }
    }

    /**
     * Follow the element without touching the layout: resize the backing store,
     * then slide the viewport by half the change so whatever was in the middle
     * of the canvas stays there. Without the slide, opening a 22rem inspector
     * would shift the graph 11rem to the right of where the reader left it.
     */
    function handleResize() {
      if (disposed) return;
      const previous = { width: view.width, height: view.height };
      sizeCanvas();
      const dx = (view.width - previous.width) / 2;
      const dy = (view.height - previous.height) / 2;
      if (dx !== 0 || dy !== 0) {
        viewportRef.current = clampPan(
          {
            ...viewportRef.current,
            offsetX: viewportRef.current.offsetX + dx,
            offsetY: viewportRef.current.offsetY + dy,
          },
          { width: view.width, height: view.height },
        );
      }
      redrawRef.current?.();
    }

    renderGraph();
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(handleResize);
      resizeObserver.observe(parent);
    }

    return () => {
      disposed = true;
      resizeObserver?.disconnect();
      cancelFrame();
      redrawRef.current = null;
    };
  }, [edges, height, highlightedNodeKeys, nodes]);

  const updateViewport = useCallback((viewport: GraphViewport) => {
    const canvas = canvasRef.current;
    const next = canvas ? clampPan(viewport, canvasSize(canvas)) : viewport;
    viewportRef.current = next;
    setZoomPercent(Math.round(next.scale * 100));
    redrawRef.current?.();
  }, []);

  function focusPreview() {
    if (!connectionPreview || !canvasRef.current) return;
    const pair = hitNodesRef.current.filter((node) => node.key === connectionPreview.source || node.key === connectionPreview.target);
    if (pair.length !== 2) return;
    const size = canvasSize(canvasRef.current);
    const middle = { x: (pair[0].x + pair[1].x) / 2, y: (pair[0].y + pair[1].y) / 2 };
    const scale = clampZoom(Math.min(1.5, Math.max(1, size.width - 160) / (Math.abs(pair[0].x - pair[1].x) + 100), Math.max(1, size.height - 160) / (Math.abs(pair[0].y - pair[1].y) + 100)));
    updateViewport({ scale, offsetX: size.width / 2 - middle.x * scale, offsetY: size.height / 2 - middle.y * scale });
  }

  useEffect(() => {
    const maybeCanvas = canvasRef.current;
    if (!maybeCanvas) return;
    const canvas: HTMLCanvasElement = maybeCanvas;

    // A native listener, because React registers `onWheel` passively at the
    // root: preventDefault() there is ignored and the page scrolls behind the
    // zoom.
    function handleWheel(event: globalThis.WheelEvent) {
      event.preventDefault();
      const anchor = canvasPoint(canvas, event.clientX, event.clientY);
      const factor = Math.exp(-event.deltaY * WHEEL_SENSITIVITY);
      updateViewport(
        zoomViewport(viewportRef.current, viewportRef.current.scale * factor, anchor),
      );
    }

    canvas.addEventListener("wheel", handleWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", handleWheel);
  }, [updateViewport]);

  function zoomAt(requestedScale: number, anchor: Point) {
    updateViewport(zoomViewport(viewportRef.current, requestedScale, anchor));
  }

  function canvasCentre(): Point {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const { width, height } = canvasSize(canvas);
    return { x: width / 2, y: height / 2 };
  }

  function zoomBy(factor: number) {
    zoomAt(viewportRef.current.scale * factor, canvasCentre());
  }

  function resetView() {
    updateViewport({ ...DEFAULT_VIEWPORT });
  }

  function startPan(event: PointerEvent<HTMLCanvasElement>) {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    panRef.current = {
      pointerId: event.pointerId,
      start: canvasPoint(event.currentTarget, event.clientX, event.clientY),
      offsetX: viewportRef.current.offsetX,
      offsetY: viewportRef.current.offsetY,
    };
    didDragRef.current = false;
  }

  function updateHover(event: PointerEvent<HTMLCanvasElement>) {
    const point = graphPointFromCanvas(
      canvasPoint(event.currentTarget, event.clientX, event.clientY),
      viewportRef.current,
    );
    const next = hitTestGraph(
      point.x,
      point.y,
      hitNodesRef.current,
      hitEdgesRef.current,
      viewportRef.current.scale,
    );
    const previous = hoveredSelectionRef.current;
    const previousKey = previous?.kind === "node"
      ? `node:${previous.key}`
      : previous
        ? `edge:${previous.edge.source}:${previous.edge.target}:${previous.edge.type}`
        : "";
    const nextKey = next?.kind === "node"
      ? `node:${next.key}`
      : next
        ? `edge:${next.edge.source}:${next.edge.target}:${next.edge.type}`
        : "";
    if (previousKey === nextKey) return;
    hoveredSelectionRef.current = next;
    setIsHoveringInteractive(Boolean(next));
    redrawRef.current?.();
  }

  function clearHover() {
    if (!hoveredSelectionRef.current) return;
    hoveredSelectionRef.current = null;
    setIsHoveringInteractive(false);
    redrawRef.current?.();
  }

  function continuePan(event: PointerEvent<HTMLCanvasElement>) {
    const pan = panRef.current;
    if (!pan) {
      updateHover(event);
      return;
    }
    if (pan.pointerId !== event.pointerId) return;
    const point = canvasPoint(event.currentTarget, event.clientX, event.clientY);
    const deltaX = point.x - pan.start.x;
    const deltaY = point.y - pan.start.y;
    if (Math.hypot(deltaX, deltaY) >= DRAG_THRESHOLD) {
      didDragRef.current = true;
    }
    // Offsets come from the gesture start, not the previous frame, so clamping
    // at the edge cannot accumulate drift.
    updateViewport({
      ...viewportRef.current,
      offsetX: pan.offsetX + deltaX,
      offsetY: pan.offsetY + deltaY,
    });
  }

  function finishPan(event: PointerEvent<HTMLCanvasElement>) {
    if (panRef.current?.pointerId !== event.pointerId) return;
    event.currentTarget.releasePointerCapture?.(event.pointerId);
    panRef.current = null;
  }

  function selectAt(event: MouseEvent<HTMLCanvasElement>) {
    if (didDragRef.current) {
      didDragRef.current = false;
      return;
    }
    const canvas = event.currentTarget;
    const point = graphPointFromCanvas(
      canvasPoint(canvas, event.clientX, event.clientY),
      viewportRef.current,
    );
    selectionHandlerRef.current?.(hitTestGraph(
      point.x,
      point.y,
      hitNodesRef.current,
      hitEdgesRef.current,
      viewportRef.current.scale,
    ));
  }

  return (
    <>
      {connectionPreview ? <div className="absolute left-3 top-3 z-10 flex flex-wrap items-center gap-2 rounded-md bg-background/90 px-3 py-2 text-xs text-muted">
        <span>Suggested link preview · not yet approved</span>
        <button type="button" onClick={focusPreview} className="min-h-9 rounded-md px-2 text-accent-bright hover:bg-surface/50">Focus pair</button>
      </div> : null}
      <canvas
        ref={attachCanvas}
        role="img"
        aria-label={`Knowledge graph: ${nodes.length} nodes, ${edges.filter((edge) => !hideAgentEdges || (edge.origin !== "agent" && edge.type !== "AGENT_RELATIONSHIP")).length} connections${connectionPreview ? ", one suggested connection preview" : ""}`}
        aria-describedby="graph-interaction-help"
        className={`absolute inset-0 block size-full touch-none ${
          isHoveringInteractive
            ? "cursor-pointer"
            : "cursor-grab active:cursor-grabbing"
        }`}
        onClick={selectAt}
        onPointerDown={startPan}
        onPointerMove={continuePan}
        onPointerUp={finishPan}
        onPointerCancel={finishPan}
        onPointerLeave={() => {
          if (!panRef.current) clearHover();
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") selectionHandlerRef.current?.(null);
          if (event.key === "+" || event.key === "=") {
            event.preventDefault();
            zoomBy(ZOOM_STEP);
          }
          if (event.key === "-") {
            event.preventDefault();
            zoomBy(1 / ZOOM_STEP);
          }
          if (event.key === "0") {
            event.preventDefault();
            resetView();
          }
        }}
        tabIndex={0}
      />
      <div
        role="group"
        aria-label="Graph view controls"
        className="absolute bottom-4 left-4 z-10 flex items-center gap-1 rounded-xl border border-[var(--cortex-graph-divider)] bg-background/85 p-1 shadow-lg backdrop-blur-sm"
      >
        <button
          type="button"
          aria-label="Zoom out"
          title="Zoom out"
          onClick={() => zoomBy(1 / ZOOM_STEP)}
          className="grid size-9 place-items-center rounded-lg text-lg text-muted transition-colors hover:bg-surface hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          −
        </button>
        <span
          aria-label={`Zoom level ${zoomPercent}%`}
          className="min-w-12 px-1 text-center font-mono text-[0.6875rem] text-subtle"
        >
          {zoomPercent}%
        </span>
        <button
          type="button"
          aria-label="Zoom in"
          title="Zoom in"
          onClick={() => zoomBy(ZOOM_STEP)}
          className="grid size-9 place-items-center rounded-lg text-lg text-muted transition-colors hover:bg-surface hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          +
        </button>
        <span aria-hidden="true" className="mx-1 h-5 w-px bg-[var(--cortex-graph-divider)]" />
        <button
          type="button"
          onClick={resetView}
          className="min-h-9 rounded-lg px-3 text-xs font-medium text-muted transition-colors hover:bg-surface hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
        >
          Reset view
        </button>
      </div>
    </>
  );
}
