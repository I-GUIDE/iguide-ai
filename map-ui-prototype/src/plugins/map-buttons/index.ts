// A panel's map button, applied to the map (architecture stage 221). The tools plugin draws
// declared panels and owns the `panel.actions` slot; the map owns the layers. This plugin joins
// the two, so neither imports the other, and with either left out the button is drawn disabled.
// It also puts a panel declared for the map on the map (stage 227): the tools plugin holds the open
// panel and draws it (`PlacedPanel`), the map gives it a place (`map.controls`). And an area field
// reads the region drawn on the map (stage 230).
import type { FrontendPlugin } from '../../shell/plugin';
import { createElement } from 'react';

import { areaText, type LayerView, type MapButton } from '../../panels';
import { describeMapAction } from '../map/layerHost';
import { buttonAction } from '../map/panelAction';
import { changeLayers, fitLayer, layersNow, polygonBBox, regionNow } from '../map/store';
import { PlacedPanel } from '../tools';
import { LayerList, LegendView } from './views';

export const plugin: FrontendPlugin = {
  id: 'map-buttons',
  setup(host) {
    host.add('panel.actions', {
      run(button, _values, shell) {
        const a = buttonAction(layersNow(), (button as MapButton).map);
        if ('none' in a) return a.none;
        const said = describeMapAction(a, layersNow());
        // The camera is the map's business, as for the agent's zoom_to (turn.ts).
        if (a.action === 'zoom_to') fitLayer(a.ids[0]); else changeLayers(a);
        shell.openMain('map', { background: true });
        return said;
      },
    }, { key: 'map' });
    // A panel's layer list and legend (stage 226), drawn from the map's own layer state.
    host.add('panel.elements', {
      Component: ({ el }) => createElement(LayerList, { el: el as LayerView }),
    }, { key: 'layers' });
    host.add('panel.elements', {
      Component: ({ el }) => createElement(LegendView, { el: el as LayerView }),
    }, { key: 'legend' });
    // A panel declared for the map (stage 227) is a card over it, and opening one brings the map
    // to the front. It stays open across tabs: it belongs to the map, not to the Tools tab.
    host.add('panel.places', { open: (shell) => shell.openMain('map') }, { key: 'map' });
    // An area field (stage 230) takes the region drawn on the map, as west,south,east,north.
    host.add('panel.fields', {
      // With nothing drawn yet, the map comes to the front so the user can draw one.
      read: (shell) => { const r = regionNow(); if (!r) shell.openMain('map'); return r ? areaText(polygonBBox(r)) : null; },
      empty: 'Draw a region on the map first (right-drag on the map)',
    }, { key: 'area' });
    host.add('map.controls', { Component: () => createElement(PlacedPanel, { place: 'map' }) });
  },
};
