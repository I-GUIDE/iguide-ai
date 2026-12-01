import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import { loadPlugins } from './plugins';
import { host } from './shell/host';
import './styles.css';

// Plugins register before the first render, so the page is assembled once and a registration
// that fails does so at load, not at the click that would have needed it.
void loadPlugins(host).then(() => {
  ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
      <App />
    </React.StrictMode>,
  );
});
