// A panel's map button, applied to the map (architecture stage 221). The tools plugin draws
// declared panels and owns the `panel.actions` slot; the map owns the layers. This plugin joins
// the two, so neither imports the other, and with either left out the button is drawn disabled.
import type { FrontendPlugin } from '../../shell/plugin';
import { createElement } from 'react';

import type { LayerView, MapButton } from '../../panels';
import { describeMapAction } from '../map/layerHost';
import { buttonAction } from '../map/panelAction';
import { changeLayers, fitLayer, layersNow } from '../map/store';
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
  },
};
