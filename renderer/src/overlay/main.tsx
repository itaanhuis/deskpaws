import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createStore, StoreContext } from '../shared/store';
import { Overlay } from './Overlay';
import './overlay.css';

const store = createStore('overlay');

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <StoreContext.Provider value={store}>
      <Overlay />
    </StoreContext.Provider>
  </StrictMode>,
);
