import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import ReactGridLayout, { useContainerWidth } from 'react-grid-layout'
import 'react-grid-layout/css/styles.css'
import 'react-resizable/css/styles.css'
import { api, type PaperSummary } from '../api'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { useMe } from '../auth'
import ChartPanel from '../market/ChartPanel'
import { Credits, MarketState } from '../market/MarketHeader'
import { useSavedLayout } from '../market/useSaved'
import MyPosition, { PositionTotals } from '../position/MyPosition'
import SnapshotPanel from '../snapshot/SnapshotPanel'
import { usePosition } from '../position/usePosition'
import Watchlist from '../market/Watchlist'
import ContractWatchlist from '../market/ContractWatchlist'
import { formatMoney } from '../money'
import { addTile, applyPositions, COLS, removeTile, samePositions, stackOrder, TILE_INFO, updateTile, type Dashboard, type Tile, type TileKind } from './tiles'
import './dashboard.css'

const ROW_HEIGHT = 40
const PHONE_WIDTH = 700

function OpenTrades() {
  const [s, setS] = useState<PaperSummary | null>(null)
  useEffect(() => {
    const load = () => document.visibilityState === 'visible' && api<PaperSummary>('GET', '/api/paper').then(setS).catch(() => undefined)
    void load()
    const timer = window.setInterval(load, 15_000)
    return () => window.clearInterval(timer)
  }, [])
  if (!s) return <p className="muted">Loading…</p>
  if (!s.positions.length) return <p className="muted">No open paper trades. Place one in <Link to="/live">Live Trader</Link>.</p>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr><th>Contract</th><th className="right">Qty</th><th className="right">Entry</th><th className="right">Current</th><th className="right">P/L $</th><th className="right">P/L %</th></tr>
        </thead>
        <tbody>
          {s.positions.map((p) => (
            <tr key={p.id}>
              <td><span className="sym">{p.label}</span></td>
              <td className="num right">{p.quantity}</td>
              <td className="num right">{formatPrice(p.entry_price)}</td>
              <td className="num right">{formatPrice(p.price)}</td>
              <td className={`num right ${changeClass(p.pl)}`}>{formatMoney(p.pl, true)}</td>
              <td className={`num right ${changeClass(p.pl_pct)}`}>{formatPct(p.pl_pct)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function TileBody({ tile, onChange, onPickSymbol, ticker }: { tile: Tile; onChange: (c: Partial<Tile>) => void; onPickSymbol: (s: string) => void; ticker: string }) {
  switch (tile.kind) {
    case 'totals':
      return null
    case 'watchlist':
      return <Watchlist onPick={onPickSymbol} />
    case 'chart':
      return (
        <ChartPanel
          symbol={tile.symbol ?? 'SPY'}
          timeframe={tile.timeframe ?? '1D'}
          onChange={(symbol, timeframe) => onChange({ symbol, timeframe })}
        />
      )
    case 'trades':
      return <OpenTrades />
    case 'contracts':
      return <ContractWatchlist contracts={tile.contracts ?? []} defaultSymbol={ticker || 'TSLA'} onChange={(contracts) => onChange({ contracts })} />
  }
}

export default function DashboardPage() {
  const me = useMe()
  const ticker = me.settings.watchlist.default_ticker
  const { value, update, replace, error } = useSavedLayout<Dashboard>('/api/layouts/dashboard')
  const [editing, setEditing] = useState(false)
  const [positionOpen, setPositionOpen] = useState(false)
  const [snapshotOpen, setSnapshotOpen] = useState(false)
  const pos = usePosition()
  const [adding, setAdding] = useState<TileKind>('chart')
  const { width, containerRef, mounted } = useContainerWidth()
  // Account totals now live in the My Position strip at the top, so an old "totals" tile is not drawn.
  const tiles = (value?.tiles ?? []).filter((t) => t.kind !== 'totals')
  const phone = mounted && width < PHONE_WIDTH

  function save(next: Tile[]) {
    update({ tiles: next.filter((t) => t.kind !== 'totals') })
  }

  function pickSymbol(symbol: string) {
    const chart = tiles.find((t) => t.kind === 'chart')
    if (chart) save(updateTile(tiles, chart.id, { symbol }))
  }

  async function reset() {
    if (!window.confirm('Put the dashboard back to the starting tiles?')) return
    replace(await api<Dashboard>('DELETE', '/api/layouts/dashboard'))
  }

  const tileView = (t: Tile) => (
    <div key={t.id} className="panel tile">
      <div className={`tile-head ${editing ? 'drag-handle' : ''}`}>
        <h2>{t.kind === 'chart' ? `${TILE_INFO.chart.label}` : TILE_INFO[t.kind].label}</h2>
        {editing && (
          <button className="btn btn-small btn-danger tile-remove" onClick={() => save(removeTile(tiles, t.id))} aria-label={`Remove ${TILE_INFO[t.kind].label}`}>
            Remove
          </button>
        )}
      </div>
      <div className="tile-body">
        <TileBody tile={t} onChange={(c) => save(updateTile(tiles, t.id, c))} onPickSymbol={pickSymbol} ticker={ticker} />
      </div>
    </div>
  )

  return (
    <section className="page page-wide">
      <div className="page-head">
        <h1 className="page-title">Dashboard</h1>
        <MarketState />
        <div className="actions">
          <button className={`btn ${snapshotOpen ? 'btn-primary' : ''}`} onClick={() => setSnapshotOpen((o) => !o)}>
            Add snapshot
          </button>
          <button className={`btn position-btn ${positionOpen ? '' : 'btn-primary'}`} onClick={() => setPositionOpen((o) => !o)}>
            My Position
          </button>
        </div>
      </div>
      <div className="panel position-strip">
        <div className="position-strip-head">
          <h2>My Position</h2>
          {pos.error && <span className="msg msg-error">{pos.error}</span>}
          {pos.data && pos.data.totals.count === 0 && !positionOpen && (
            <button className="btn btn-small" onClick={() => setPositionOpen(true)}>Add your cash, shares and contracts</button>
          )}
        </div>
        <PositionTotals data={pos.data} />
      </div>
      {snapshotOpen && <SnapshotPanel holdings={pos.data?.holdings ?? []} defaultSymbol={ticker || 'TSLA'} onClose={() => setSnapshotOpen(false)} />}
      <MyPosition data={pos.data} onSaved={pos.setData} open={positionOpen} onClose={() => setPositionOpen(false)} defaultSymbol={ticker || 'TSLA'} />
      <div className="actions">
        {!phone && (
          <button className={`btn btn-small ${editing ? 'btn-primary' : ''}`} onClick={() => setEditing((e) => !e)}>
            {editing ? 'Done' : 'Edit layout'}
          </button>
        )}
        {editing && (
          <>
            <select className="select select-small" value={adding} onChange={(e) => setAdding(e.target.value as TileKind)} aria-label="Tile to add">
              {(Object.keys(TILE_INFO) as TileKind[]).filter((k) => k !== 'totals').map((k) => (
                <option key={k} value={k}>
                  {TILE_INFO[k].label}
                </option>
              ))}
            </select>
            <button className="btn btn-small" onClick={() => save(addTile(tiles, adding, ticker))}>
              Add tile
            </button>
            <button className="btn btn-small" onClick={reset}>
              Reset to start
            </button>
            <span className="muted">Drag a tile by its title. Resize from the bottom-right corner.</span>
          </>
        )}
      </div>
      {error && <p className="msg msg-error">{error}</p>}
      <div ref={containerRef} className="dash">
        {value && tiles.length === 0 && <p className="muted">No tiles. Use Edit layout → Add tile.</p>}
        {value && mounted && phone && <div className="dash-stack">{stackOrder(tiles).map(tileView)}</div>}
        {value && mounted && !phone && (
          <ReactGridLayout
            width={width}
            layout={tiles.map((t) => ({ i: t.id, x: t.x, y: t.y, w: t.w, h: t.h, minW: TILE_INFO[t.kind].minW, minH: TILE_INFO[t.kind].minH }))}
            gridConfig={{ cols: COLS, rowHeight: ROW_HEIGHT, margin: [16, 16], containerPadding: [0, 0] }}
            dragConfig={{ enabled: editing, handle: '.drag-handle', bounded: false }}
            resizeConfig={{ enabled: editing, handles: ['se'] }}
            onLayoutChange={(layout) => {
              const next = applyPositions(tiles, layout)
              if (!samePositions(tiles, next)) save(next)
            }}
          >
            {tiles.map(tileView)}
          </ReactGridLayout>
        )}
      </div>
      <Credits />
    </section>
  )
}
