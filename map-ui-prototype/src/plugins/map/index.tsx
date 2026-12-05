// The map, as a frontend plugin (plugin-system-plan.md, "A small core, and everything else a
// plugin", step 1; architecture stage 134).
//
// Everything the page does with a map is registered here: the pane beside the chat, the Map
// button in the composer, the layer events of a turn, the layers of a saved conversation, the
// preview of an uploaded GeoJSON, and the offline demo. The shell imports none of it. With this
// plugin left out the page is a chat page, tells the agent so (`chatOnly`), and never fetches
// MapLibre or deck.gl.
import type { ComponentType } from 'react';
import type { ChatMessage } from '../../components/ChatPanel';
import { useShell } from '../../shell/ShellContext';
import type { FrontendPlugin } from '../../shell/plugin';
import { MapEffects, MapPane } from './MapPane';
import { runOffline } from './offline';
import { mapSession, mapUpload } from './session';
import { onSeamReleased, setRegion, useMap } from './store';
import { mapTurn } from './turn';

declare module '../../shell/plugin' {
  interface SlotTypes {
    /** Cards over the map, at its top right: a panel a plugin declares for the map (stage 227,
     *  filled by `../map-buttons`). Each entry draws itself, or nothing. */
    'map.controls': { Component: ComponentType };
  }
}

/** Map lives with the composer controls, left of Attach: it is a thing you reach for while
 *  composing, and selecting a region needs the map open first. */
function MapButton() {
  const shell = useShell();
  const on = shell.mainOpen && shell.mainKey === 'map';
  return (
    // A toggle button (stage 145): aria-pressed carries the state, so its name stays the same.
    <button type="button" className={`circle map ${on ? 'on' : ''}`} aria-pressed={on}
            onClick={() => shell.toggleMain('map')} aria-label="Map"
            title={on ? 'Hide the map'
                      : 'Show the map, then right-click or right-drag on it to draw a region'}>
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
           strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M9 3.5 3.4 5.6a1 1 0 0 0-.65.94v13.2a.7.7 0 0 0 .95.65L9 18.5l6 2 5.6-2.1a1 1 0 0 0 .65-.94V4.26a.7.7 0 0 0-.95-.65L15 5.5Z" />
        <path d="M9 3.5v15M15 5.5v15" />
      </svg>
    </button>
  );
}

/** Only the control that DOES something. The hint that used to sit here repeated what the
 *  greeting and the numbered steps already say, and "◇ spatial on" reported a setting rather
 *  than offering an action — two lines of chrome above every conversation to say nothing new.
 *  An empty bar is not rendered at all. */
function RegionToolbar() {
  const shell = useShell();
  const hasRegion = useMap((s) => !!s.drawnRegion);
  if (!shell.pref<boolean>('spatial', true) || !hasRegion) return null;
  return (
    <div className="toolbar">
      <button onClick={() => { setRegion(null); shell.push({ role: 'agent', text: 'Region cleared.' }); }}>Clear region</button>
    </div>
  );
}

function SpatialSetting() {
  const shell = useShell();
  return (
    <label className="chk"><input type="checkbox" checked={shell.pref<boolean>('spatial', true) !== false} onChange={(e) => shell.setPref('spatial', e.target.checked)} /> Spatial tools (maps, OSM/Overpass, geo search) — off = pure chat</label>
  );
}

/** Layers the agent sent this turn that did not draw, one sentence each (layerLoad.ts). On the
 *  card because the answer may say they are on the map, and the trace is folded. */
const warningsOf = (m: ChatMessage): string[] => {
  const w = (m as { mapWarnings?: unknown }).mapWarnings;
  return Array.isArray(w) ? (w as string[]) : [];
};
function MapWarnings({ m }: { m: ChatMessage }) {
  return (
    <div className="map-warn" role="status">
      {warningsOf(m).map((w, i) => <p key={i}>⚠ {w.replace(/^map: /, '')}</p>)}
    </div>
  );
}

export const plugin: FrontendPlugin = {
  id: 'map',
  setup(host) {
    host.declare('map.controls', { kind: 'list', about: 'Cards over the map, at its top right (a panel declared for the map).' });
    host.add('main', {
      Component: MapPane, label: 'Map', onResizeEnd: onSeamReleased, onShown: onSeamReleased,
      greeting: 'Explore spatial data and analysis with I-GUIDE AI by asking questions and interacting directly with maps. The map opens automatically when you share location-related information, or select Map to open it yourself. Then, right-click or right-drag to select an area.',
      stoppedNote: 'Anything already on the map stays; ask me something else.',
    }, { key: 'map', order: 10 });
    host.add('app.effects', { Component: MapEffects });
    host.add('composer.buttons', { Component: MapButton }, { order: 10 });
    host.add('chat.toolbar', { Component: RegionToolbar });
    host.add('settings.rows', { Component: SpatialSetting });
    host.add('answer.sections', { has: (m) => warningsOf(m).length > 0, Component: MapWarnings });
    host.add('turn', mapTurn);
    host.add('session', mapSession);
    host.add('upload', mapUpload);
    host.add('chat.offline', runOffline);
  },
};
