import React, { useState } from "react";
import ReactDOM from "react-dom";

function Counter() {
  const [count, setCount] = useState(0);
  return <button id="increment" onClick={() => setCount(value => value + 1)}>{count}</button>;
}

window.fixtureReactVersion = React.version;
ReactDOM.render(<Counter />, document.getElementById("root"));
