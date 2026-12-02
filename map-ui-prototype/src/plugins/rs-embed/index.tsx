// rs-embed's operations panel, as a frontend plugin (architecture stage 134). It fills the
// `panel.widgets` slot under the name the backend plugin's manifest gives, so opening that
// plugin's panel under Tools draws it. It needs the map plugin: without it this one is left out.
import { bboxToFC } from '../map/mapFit';
import type { FrontendPlugin } from '../../shell/plugin';
import { fitView, layersNow, regionNow } from '../map/store';
import { RS_SUGGESTIONS, RsPanel } from './RsPanel';

// Where the operations land you. The demo is about this pair of cities, and a map opened over
// the whole country asks the visitor to go and find the subject first.
const CHAMPAIGN_URBANA: [number, number, number, number] = [-88.32, 40.05, -88.14, 40.16];

export const plugin: FrontendPlugin = {
  id: 'rs-embed',
  setup(host) {
    host.add('panel.widgets', {
      Component: RsPanel,
      suggestions: RS_SUGGESTIONS,
      onOpen(shell) {
        // The operations are ABOUT the map: there is no drawing a region on a map that is not on
        // screen, so opening the panel opens the map. Closing it does not close the map again;
        // by then the user may have put something on it.
        shell.openMain('map');
        // Land on the subject, but only when there is nothing of the user's to displace.
        // fitView carries the waiting: the map may not have loaded yet.
        if (!layersNow().length && !regionNow()) fitView(bboxToFC(CHAMPAIGN_URBANA));
      },
    }, { key: 'rs-embed-operations' });
  },
};
