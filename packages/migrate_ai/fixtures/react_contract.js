"use strict";

const button = () => document.getElementById("increment");
let clicked = false;
const poll = setInterval(() => {
  const current = button();
  if (!current) return;
  if (!clicked && current.textContent === "0") {
    clicked = true;
    current.click();
  } else if (clicked && current.textContent === "1") {
    document.documentElement.dataset.contract = "passed";
    document.documentElement.dataset.reactVersion = window.fixtureReactVersion;
    clearInterval(poll);
  }
}, 10);

setTimeout(() => clearInterval(poll), 2000);
