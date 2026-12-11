import SecurityIcon from "@mui/icons-material/esm/SecurityOutlined.js";
import Controls from "./Controls.jsx";

export default {
  nav: [{ text: "Security controls", href: "#/security/controls", icon: SecurityIcon, match: ["#/security/controls"] }],
  routes: [{ pattern: "/security/controls", component: Controls }],
};
