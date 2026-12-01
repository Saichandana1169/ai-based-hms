const express = require("express"), path = require("path");
const app = express(), API = process.env.API_URL || "http://localhost:8000";
app.get("/config.js", (_, r) => r.type("js").send(`window.API_URL=${JSON.stringify(API)};`));
app.use(express.static(path.join(__dirname, "public")));
app.listen(process.env.PORT || 3000, () => console.log("Frontend on http://localhost:" + (process.env.PORT || 3000)));
