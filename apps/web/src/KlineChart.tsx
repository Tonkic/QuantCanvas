import { useCallback, useEffect, useRef, useState } from "react";
import {
  LineType,
  OverlayMode,
  PolygonType,
  TooltipShowRule,
  TooltipShowType,
  dispose,
  getSupportedOverlays,
  init,
  registerOverlay,
  type Chart,
  type OverlayCreate,
  type OverlayEvent,
} from "klinecharts";
import type { Bar, StrategyAnnotation } from "./types";
import {
  loadDrawings,
  saveDrawings,
  serializeOverlays,
  type DrawingName,
  type SavedDrawing,
} from "./drawings";

const drawingGroup = "quantcanvas-user-drawings";

if (!getSupportedOverlays().includes("quantcanvasRect")) {
  registerOverlay({
    name: "quantcanvasRect",
    totalStep: 3,
    needDefaultPointFigure: true,
    needDefaultXAxisFigure: true,
    needDefaultYAxisFigure: true,
    createPointFigures: ({ coordinates }) => {
      if (coordinates.length !== 2) return [];
      const [first, second] = coordinates;
      return [
        {
          type: "rect",
          attrs: {
            x: Math.min(first.x, second.x),
            y: Math.min(first.y, second.y),
            width: Math.abs(second.x - first.x),
            height: Math.abs(second.y - first.y),
          },
          styles: {
            style: PolygonType.StrokeFill,
            color: "rgba(98, 127, 243, 0.14)",
            borderColor: "#7690ff",
            borderSize: 1,
            borderStyle: LineType.Solid,
            borderDashedValue: [4, 4],
            borderRadius: 0,
          },
        },
      ];
    },
  });
}

type Tool = "select" | DrawingName;

export function KlineChart({
  bars,
  drawingKey,
  dataKey,
  annotations = [],
}: {
  bars: Bar[];
  drawingKey: string;
  dataKey: string;
  annotations?: StrategyAnnotation[];
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<Chart | null>(null);
  const appliedKeyRef = useRef<string | null>(null);
  const appliedDataKeyRef = useRef<string | null>(null);
  const appliedBarsRef = useRef<Bar[]>([]);
  const interactingRef = useRef(false);
  const pendingBarsRef = useRef<Bar[] | null>(null);
  const idsRef = useRef<string[]>([]);
  const annotationIdsRef = useRef<string[]>([]);
  const drawingsRef = useRef<Map<string, SavedDrawing>>(new Map());
  const drawingKeyRef = useRef(drawingKey);
  const undoRef = useRef<SavedDrawing[][]>([]);
  const redoRef = useRef<SavedDrawing[][]>([]);
  const restoringRef = useRef(false);
  const [tool, setTool] = useState<Tool>("select");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [historyVersion, setHistoryVersion] = useState(0);

  const applyBarsWithoutReset = useCallback((nextBars: Bar[]) => {
    const chart = chartRef.current;
    if (!chart) return;
    if (nextBars.length === 0) {
      chart.clearData();
      appliedBarsRef.current = [];
      return;
    }
    const previousByTimestamp = new Map(
      appliedBarsRef.current.map((bar) => [bar.timestamp, bar]),
    );
    for (const bar of nextBars) {
      const old = previousByTimestamp.get(bar.timestamp);
      const changed =
        !old ||
        old.open !== bar.open ||
        old.high !== bar.high ||
        old.low !== bar.low ||
        old.close !== bar.close ||
        old.volume !== bar.volume;
      if (changed) chart.updateData(bar);
    }
    appliedBarsRef.current = nextBars;
  }, []);

  const finishInteraction = useCallback(() => {
    interactingRef.current = false;
    const pending = pendingBarsRef.current;
    pendingBarsRef.current = null;
    if (pending) applyBarsWithoutReset(pending);
  }, [applyBarsWithoutReset]);

  const currentSnapshot = useCallback(
    () => Array.from(drawingsRef.current.values()),
    [],
  );

  const commit = useCallback(() => {
    if (restoringRef.current) return;
    const next = currentSnapshot();
    const previous = undoRef.current.at(-1) ?? [];
    if (JSON.stringify(previous) !== JSON.stringify(next)) {
      undoRef.current.push(next);
      redoRef.current = [];
      setHistoryVersion((value) => value + 1);
    }
    saveDrawings(drawingKeyRef.current, next);
  }, [currentSnapshot]);

  const callbacks = useCallback(
    (): Partial<OverlayCreate> => ({
      onDrawEnd: (event: OverlayEvent) => {
        if (!idsRef.current.includes(event.overlay.id))
          idsRef.current.push(event.overlay.id);
        const [drawing] = serializeOverlays([event.overlay]);
        if (drawing) drawingsRef.current.set(event.overlay.id, drawing);
        setTool("select");
        setSelectedId(event.overlay.id);
        commit();
        finishInteraction();
        return false;
      },
      onSelected: (event: OverlayEvent) => {
        setSelectedId(event.overlay.id);
        return false;
      },
      onDeselected: () => {
        setSelectedId(null);
        return false;
      },
      onPressedMoveStart: () => {
        interactingRef.current = true;
        return false;
      },
      onPressedMoveEnd: (event: OverlayEvent) => {
        const [drawing] = serializeOverlays([event.overlay]);
        if (drawing) drawingsRef.current.set(event.overlay.id, drawing);
        commit();
        finishInteraction();
        return false;
      },
      onRemoved: (event: OverlayEvent) => {
        idsRef.current = idsRef.current.filter((id) => id !== event.overlay.id);
        drawingsRef.current.delete(event.overlay.id);
        setSelectedId((id) => (id === event.overlay.id ? null : id));
        commit();
        return false;
      },
    }),
    [commit, finishInteraction],
  );

  const createSaved = useCallback(
    (drawing: SavedDrawing) => {
      const id = chartRef.current?.createOverlay(
        {
          name: drawing.name,
          groupId: drawingGroup,
          points: drawing.points,
          mode: OverlayMode.WeakMagnet,
          modeSensitivity: 8,
          ...callbacks(),
        },
        "candle_pane",
      );
      if (typeof id === "string") {
        idsRef.current.push(id);
        drawingsRef.current.set(id, drawing);
      }
    },
    [callbacks],
  );

  const restore = useCallback(
    (drawings: SavedDrawing[]) => {
      const chart = chartRef.current;
      if (!chart) return;
      restoringRef.current = true;
      idsRef.current.forEach((id) => chart.removeOverlay(id));
      idsRef.current = [];
      drawingsRef.current.clear();
      drawings.forEach(createSaved);
      restoringRef.current = false;
      setSelectedId(null);
      saveDrawings(drawingKeyRef.current, drawings);
    },
    [createSaved],
  );

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const chart = init(container);
    chartRef.current = chart;
    chart?.setStyles({
      grid: {
        horizontal: { color: "#1c2633" },
        vertical: { color: "#1c2633" },
      },
      candle: {
        bar: {
          upColor: "#25c89a",
          downColor: "#ff5c72",
          noChangeColor: "#8b98a7",
          upBorderColor: "#25c89a",
          downBorderColor: "#ff5c72",
          noChangeBorderColor: "#a6b0bd",
          upWickColor: "#72efc8",
          downWickColor: "#ff8b9a",
          noChangeWickColor: "#c6ced8",
        },
        tooltip: {
          showRule: TooltipShowRule.FollowCross,
          showType: TooltipShowType.Standard,
        },
      },
      overlay: {
        point: {
          color: "#0d131c",
          borderColor: "#7690ff",
          activeColor: "#7690ff",
          activeBorderColor: "#fff",
        },
        line: { color: "#7690ff", size: 1.5 },
      },
      xAxis: { axisLine: { color: "#263244" }, tickText: { color: "#77869a" } },
      yAxis: { axisLine: { color: "#263244" }, tickText: { color: "#77869a" } },
      separator: { color: "#263244" },
      crosshair: {
        horizontal: { line: { color: "#6f83ff" } },
        vertical: { line: { color: "#6f83ff" } },
      },
    });
    chart?.createIndicator("VOL", false, { height: 110 });
    chart?.createIndicator("MA", false, { id: "candle_pane" });
    const observer = new ResizeObserver(() => chart?.resize());
    observer.observe(container);
    return () => {
      observer.disconnect();
      chartRef.current = null;
      dispose(container);
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (
      appliedKeyRef.current !== drawingKey ||
      appliedDataKeyRef.current !== dataKey
    ) {
      appliedBarsRef.current = bars;
      pendingBarsRef.current = null;
      if (bars.length) {
        appliedKeyRef.current = drawingKey;
        appliedDataKeyRef.current = dataKey;
        chart.applyNewData(bars);
      } else {
        appliedKeyRef.current = null;
        appliedDataKeyRef.current = null;
        chart.clearData();
      }
      return;
    }
    if (interactingRef.current) {
      pendingBarsRef.current = bars;
      return;
    }
    applyBarsWithoutReset(bars);
  }, [bars, drawingKey, dataKey, applyBarsWithoutReset]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    annotationIdsRef.current.forEach((id) => chart.removeOverlay(id));
    annotationIdsRef.current = [];
    for (const annotation of annotations) {
      const isArea = annotation.price_end !== null;
      const id = chart.createOverlay(
        {
          name: isArea ? "quantcanvasRect" : "horizontalStraightLine",
          groupId: "quantcanvas-strategy-annotations",
          lock: true,
          visible: true,
          points: isArea
            ? [
                { timestamp: annotation.timestamp, value: annotation.price },
                {
                  timestamp: bars.at(-1)?.timestamp ?? annotation.timestamp,
                  value: annotation.price_end!,
                },
              ]
            : [{ timestamp: annotation.timestamp, value: annotation.price }],
          styles: {
            line: {
              color:
                annotation.direction === "bullish"
                  ? "#25c89a"
                  : annotation.direction === "bearish"
                    ? "#ff5c72"
                    : annotation.kind === "pullback"
                      ? "#9b83f5"
                      : "#e0b45c",
              size: 1,
              dashedValue: [4, 4],
            },
          },
        },
        "candle_pane",
      );
      if (typeof id === "string") annotationIdsRef.current.push(id);
    }
  }, [annotations, bars]);

  useEffect(() => {
    drawingKeyRef.current = drawingKey;
    const saved = loadDrawings(drawingKey);
    undoRef.current = [saved];
    redoRef.current = [];
    restore(saved);
    setHistoryVersion((value) => value + 1);
  }, [drawingKey, restore]);

  function chooseTool(nextTool: Tool) {
    setTool(nextTool);
    if (nextTool === "select") {
      finishInteraction();
      return;
    }
    interactingRef.current = true;
    const id = chartRef.current?.createOverlay(
      {
        name: nextTool,
        groupId: drawingGroup,
        mode: OverlayMode.WeakMagnet,
        modeSensitivity: 8,
        ...callbacks(),
      },
      "candle_pane",
    );
    if (typeof id === "string" && !idsRef.current.includes(id))
      idsRef.current.push(id);
  }

  function undo() {
    if (undoRef.current.length <= 1) return;
    const current = undoRef.current.pop()!;
    redoRef.current.push(current);
    restore(undoRef.current.at(-1) ?? []);
    setHistoryVersion((value) => value + 1);
  }

  function redo() {
    const next = redoRef.current.pop();
    if (!next) return;
    undoRef.current.push(next);
    restore(next);
    setHistoryVersion((value) => value + 1);
  }

  function removeSelected() {
    if (!selectedId) return;
    chartRef.current?.removeOverlay(selectedId);
    idsRef.current = idsRef.current.filter((id) => id !== selectedId);
    drawingsRef.current.delete(selectedId);
    setSelectedId(null);
    commit();
  }

  function clearAll() {
    if (
      idsRef.current.length === 0 ||
      !window.confirm("清空当前交易对和周期的全部绘图？")
    )
      return;
    idsRef.current.forEach((id) => chartRef.current?.removeOverlay(id));
    idsRef.current = [];
    drawingsRef.current.clear();
    setSelectedId(null);
    commit();
  }

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if ((event.key === "Delete" || event.key === "Backspace") && selectedId)
        removeSelected();
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  });

  void historyVersion;
  return (
    <div className="chart-shell">
      <div className="drawing-toolbar" role="toolbar" aria-label="K线绘图工具">
        <ToolButton
          active={tool === "select"}
          title="选择 / 移动"
          icon="↖"
          onClick={() => chooseTool("select")}
        />
        <ToolButton
          active={tool === "segment"}
          title="趋势线"
          icon="╱"
          onClick={() => chooseTool("segment")}
        />
        <ToolButton
          active={tool === "horizontalStraightLine"}
          title="水平线"
          icon="—"
          onClick={() => chooseTool("horizontalStraightLine")}
        />
        <ToolButton
          active={tool === "quantcanvasRect"}
          title="矩形箱体"
          icon="□"
          onClick={() => chooseTool("quantcanvasRect")}
        />
        <span />
        <ToolButton
          title="撤销 Ctrl+Z"
          icon="↶"
          disabled={undoRef.current.length <= 1}
          onClick={undo}
        />
        <ToolButton
          title="重做 Ctrl+Shift+Z"
          icon="↷"
          disabled={redoRef.current.length === 0}
          onClick={redo}
        />
        <ToolButton
          title="删除选中 Delete"
          icon="⌫"
          disabled={!selectedId}
          onClick={removeSelected}
        />
        <ToolButton
          title="清空绘图"
          icon="×"
          disabled={idsRef.current.length === 0}
          onClick={clearAll}
        />
      </div>
      <div className="drawing-status">
        {tool === "select"
          ? "选择图形可拖动或删除"
          : "在图上依次点击起点、终点，再点击确认"}
      </div>
      <div className={`chart drawing-${tool}`} ref={containerRef} />
    </div>
  );
}

function ToolButton({
  active,
  disabled = false,
  title,
  icon,
  onClick,
}: {
  active?: boolean;
  disabled?: boolean;
  title: string;
  icon: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={active ? "active" : ""}
      aria-pressed={active === undefined ? undefined : active}
      disabled={disabled}
      title={title}
      aria-label={title}
      onClick={onClick}
    >
      {icon}
    </button>
  );
}
