import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createStore, StoreContext } from '../shared/store';
import { App } from './App';
import './drawer.css';

const store = createStore('drawer');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <StoreContext.Provider value={store}>
      <App />
    </StoreContext.Provider>
  </StrictMode>,
);
