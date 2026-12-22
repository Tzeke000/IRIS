import { createRoot } from "react-dom/client";
import "@fontsource-variable/saira/wdth.css";
import "../styles.css";
import "./phone.css";
import PhoneApp from "./PhoneApp";

createRoot(document.getElementById("root")!).render(<PhoneApp />);
