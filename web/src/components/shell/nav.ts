import {
  Activity, BarChart3, Boxes, ClipboardCheck, ListChecks, Database, LayoutDashboard, Map, MessageSquare, Radar, Settings, ThermometerSnowflake,
} from "lucide-react";

export const NAV = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/weather", label: "Winter intelligence", icon: ThermometerSnowflake },
  { href: "/map", label: "Vulnerability map", icon: Map },
  { href: "/gaps", label: "Warmth gap radar", icon: Radar },
  { href: "/inventory", label: "Inventory", icon: Boxes },
  { href: "/optimiser", label: "Allocation optimiser", icon: Activity },
  { href: "/impact", label: "Impact analysis", icon: BarChart3 },
  { href: "/command", label: "Agent command centre", icon: ListChecks },
  { href: "/dispatch", label: "Dispatch", icon: ClipboardCheck },
  { href: "/messages", label: "Messages", icon: MessageSquare },
  { href: "/data-quality", label: "Data quality", icon: Database },
  { href: "/settings", label: "Settings", icon: Settings },
] as const;
