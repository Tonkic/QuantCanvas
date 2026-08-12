import type { Overlay, Point } from 'klinecharts'

export type DrawingName = 'segment' | 'horizontalStraightLine' | 'quantcanvasRect'

export type SavedDrawing = {
  name: DrawingName
  points: Array<Partial<Point>>
}

const prefix = 'quantcanvas:drawings:v1:'
const supported = new Set<DrawingName>(['segment', 'horizontalStraightLine', 'quantcanvasRect'])

export function drawingStorageKey(marketKey: string): string {
  return `${prefix}${marketKey}`
}

export function loadDrawings(marketKey: string): SavedDrawing[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(drawingStorageKey(marketKey)) ?? '[]')
    if (!Array.isArray(value)) return []
    return value.filter(isDrawing)
  } catch {
    return []
  }
}

export function saveDrawings(marketKey: string, drawings: SavedDrawing[]): void {
  localStorage.setItem(drawingStorageKey(marketKey), JSON.stringify(drawings))
}

export function serializeOverlays(overlays: Array<Overlay | null>): SavedDrawing[] {
  return overlays.flatMap((overlay) => {
    if (!overlay || !supported.has(overlay.name as DrawingName) || overlay.points.length === 0) return []
    return [{
      name: overlay.name as DrawingName,
      points: overlay.points.map(({ timestamp, dataIndex, value }) => ({ timestamp, dataIndex, value })),
    }]
  })
}

function isDrawing(value: unknown): value is SavedDrawing {
  if (!value || typeof value !== 'object') return false
  const drawing = value as Partial<SavedDrawing>
  return typeof drawing.name === 'string'
    && supported.has(drawing.name as DrawingName)
    && Array.isArray(drawing.points)
    && drawing.points.every((point) => point && typeof point === 'object')
}

