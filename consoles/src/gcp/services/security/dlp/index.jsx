import SecurityIcon from "@mui/icons-material/esm/ShieldOutlined.js";
import Dlp from "./Dlp.jsx";

export default {
  nav: [{ text: "Sensitive Data Protection", href: "#/security/dlp", icon: SecurityIcon, match: ["#/security/dlp"] }],
  routes: [{ pattern: "/security/dlp", component: Dlp }],
};
