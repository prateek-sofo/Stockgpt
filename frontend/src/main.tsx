import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, MemoryRouter, Route, Routes } from "react-router-dom";
import { STATIC } from "./lib/api";
import Layout from "./components/Layout";
import News from "./pages/News";
import "./index.css";
import Data from "./pages/Data";
import Performance from "./pages/Performance";
import Record from "./pages/Record";
import Stocks from "./pages/Stocks";
import Today from "./pages/Today";
import Picks from "./pages/Picks";
import Desk from "./pages/Desk";
import Ideas from "./pages/Ideas";
import Track from "./pages/Track";
import Fund from "./pages/Fund";
import Income from "./pages/Income";
import Longterm from "./pages/Longterm";
import Market from "./pages/Market";
import Planner from "./pages/Planner";
import Ticker from "./pages/Ticker";
import Learning from "./pages/Learning";

// a published snapshot cannot use URL paths, so it keeps the route in memory
const Router = STATIC ? MemoryRouter : BrowserRouter;

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Router>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Desk />} />
          <Route path="ideas" element={<Ideas />} />
          <Route path="track" element={<Track />} />
          <Route path="fund" element={<Fund />} />
          <Route path="income" element={<Income />} />
          <Route path="picks" element={<Picks />} />
          <Route path="desk" element={<Today />} />
          <Route path="news" element={<News />} />
          <Route path="record" element={<Record />} />
          <Route path="market" element={<Market />} />
          <Route path="stocks" element={<Stocks />} />
          <Route path="performance" element={<Performance />} />
          <Route path="planner" element={<Planner />} />
          <Route path="longterm" element={<Longterm />} />
          <Route path="data" element={<Data />} />
          <Route path="learning" element={<Learning />} />
          <Route path="t/:sym" element={<Ticker />} />
        </Route>
      </Routes>
    </Router>
  </StrictMode>,
);
