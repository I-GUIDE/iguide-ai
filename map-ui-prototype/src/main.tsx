import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { loadPlugins } from './plugins';
import { host } from './shell/host';
import { TRY_RUN } from './tryRun';
import './styles.css';

async function page() {
  // A change to the page itself: the changed page is shown in place of this one (stage 349). It runs
  // this too, and is told of no other.
  const changed = TRY_RUN && await import('./tryPage').then((m) => m.changedPage(TRY_RUN!));
  if (changed) return changed;
  // Plugins register before the first render, so the page is assembled once and a registration
  // that fails does so at load, not at the click that would have needed it.
  await loadPlugins(host);
  return <App />;
}

void page().then((shown) => {
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      {shown}
    </React.StrictMode>,
  );
});
