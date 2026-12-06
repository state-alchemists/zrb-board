import React, { useCallback, useEffect, useState } from "react";
import BoardList from "./BoardList.jsx";
import CanvasView from "./CanvasView.jsx";
import { parseRoute } from "./helpers.js";

export default function App() {
  const [route, setRoute] = useState(() => parseRoute(window.location.pathname));

  useEffect(() => {
    function onPopState() {
      setRoute(parseRoute(window.location.pathname));
    }
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const openBoard = useCallback((name) => {
    const path = `/b/${encodeURIComponent(name)}`;
    window.history.pushState({}, "", path);
    setRoute({ view: "board", name });
  }, []);

  const openList = useCallback(() => {
    window.history.pushState({}, "", "/");
    setRoute({ view: "list", name: null });
  }, []);

  if (route.view === "board" && route.name) {
    return (
      <CanvasView
        key={route.name}
        name={route.name}
        onBack={openList}
        onOpen={openBoard}
      />
    );
  }

  return <BoardList onOpen={openBoard} />;
}
