"use strict";

attachGame((ticket) => {
  byId("callsign").textContent = ticket.callsign;
  byId("take").href = ticket.take;
  byId("audio").src = ticket.take;
});
