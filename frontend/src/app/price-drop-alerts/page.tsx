"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import { DashboardSidebar, DashboardTopBar, MobileSidebarProvider } from "@/components/shared/Navbar";
import { MapPin, Star, ChevronDown, RefreshCw, Trash2, Sparkles, TrendingDown, Bell } from "lucide-react";
import { useUser } from "@clerk/nextjs";

type AlertItem = {
  id: string;
  property_id: string;
  title: string;
  location: string;
  type: string;
  price: string;
  image: string;
  alertTarget: string;
  saveAmount: string;
  status: string;
  target_percentage: number;
  currentPrice: string;
  original_price_inr: number | null;
  current_price_inr: number | null;
  potential_saving_inr: number;
  price_history: { price: string; at: string | null }[];
  last_refresh_at: string | null;
  source_found: boolean | null;
  email_sent: boolean | null;
  email_error: string | null;
};

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000';
const POLL_INTERVAL_MS = 30000;

function formatInr(value: number): string {
  if (value >= 10000000) return `₹${(value / 10000000).toFixed(2)} Cr`;
  if (value >= 100000) return `₹${(value / 100000).toFixed(2)} L`;
  return `₹${Math.round(value).toLocaleString("en-IN")}`;
}

function PriceTrend({ original, current }: { original: number | null; current: number | null }) {
  const change = original && current ? ((current - original) / original) * 100 : 0;
  if (Math.abs(change) < 0.05) {
    return <span className="text-xs font-bold text-muted font-dm uppercase tracking-wider">→ No change</span>;
  }
  return (
    <span className={`text-xs font-bold font-dm uppercase tracking-wider ${change < 0 ? "text-forest" : "text-red-500"}`}>
      {change < 0 ? "↓ Down" : "↑ Up"} {Math.abs(change).toFixed(1)}%
    </span>
  );
}

export default function PriceDropAlertsPage() {
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState<string | null>(null);
  const [checkMessage, setCheckMessage] = useState("");
  const [emailConfigured, setEmailConfigured] = useState(true);
  const [openHistory, setOpenHistory] = useState<string | null>(null);
  const { user, isLoaded } = useUser();
  
  const userEmail = user?.primaryEmailAddress?.emailAddress;

  useEffect(() => {
    if (isLoaded) {
        fetchAlerts();
    }
    if (!isLoaded || !userEmail) return;
    // Pick up triggers from the background monitor without a manual reload.
    const interval = setInterval(() => fetchAlerts(true), POLL_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [isLoaded, userEmail]);

  const fetchAlerts = async (silent = false) => {
    if (!userEmail) {
        setLoading(false);
        return;
    }
    if (!silent) setLoading(true);
    try {
      let res;
      let retryCount = 0;
      while (retryCount < 3) {
        try {
          res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/alerts/?user_email=${encodeURIComponent(userEmail)}`);
          break;
        } catch (err) {
          retryCount++;
          if (retryCount >= 3) throw err;
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      }
      if (!res) throw new Error("Failed to fetch after retries");
      const json = await res.json();
      if (json.status === "success") {
        setAlerts(json.data);
        setEmailConfigured(json.email_configured !== false);
      }
    } catch (err) {
      console.error(err);
    } finally {
      setLoading(false);
    }
  };

  // Fetches current prices from the listing sites. Pass an alert ID to check just one.
  const handleCheck = async (alertId?: string) => {
    if (!userEmail || checking) return;
    setChecking(alertId || "all");
    setCheckMessage("");
    try {
      const params = new URLSearchParams({ user_email: userEmail });
      if (alertId) params.set("alert_id", alertId);
      const res = await fetch(`${API_URL}/api/alerts/check?${params}`, { method: "POST" });
      if (!res.ok) throw new Error(`Price check failed (${res.status})`);
      const json = await res.json();
      let message = `Checked ${json.checked} alert${json.checked === 1 ? "" : "s"}. `;
      message += json.triggered ? `${json.triggered} newly reached the target price.` : "No new target prices reached.";
      if (json.not_found_at_source) {
        message += ` ${json.not_found_at_source} could not be found on the source site at the last check.`;
      }
      setCheckMessage(message);
      await fetchAlerts(true);
    } catch (err) {
      console.error(err);
      setCheckMessage("Could not check prices. Please try again.");
    } finally {
      setChecking(null);
    }
  };

  const handleDelete = async (property_id: string) => {
    if (!userEmail) return;
    try {
      await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/alerts/${property_id}?user_email=${encodeURIComponent(userEmail)}`, {
        method: "DELETE"
      });
      fetchAlerts();
    } catch (err) {
      console.error(err);
    }
  };

  const handleUpdateTarget = async (alert_id: string, newTarget: number) => {
    if (!userEmail) return;
    try {
      await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/alerts/${alert_id}?user_email=${encodeURIComponent(userEmail)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_percentage: newTarget })
      });
      fetchAlerts();
    } catch (err) {
      console.error(err);
    }
  };

  return (
    <MobileSidebarProvider>
    <div className="min-h-screen bg-cream flex font-sans">
      <DashboardSidebar />
      <div className="lg:ml-[260px] flex-1 flex flex-col relative">
        <DashboardTopBar />

        {/* Header */}
        <header className="px-4 sm:px-6 py-4 sm:py-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-border-custom bg-surface sticky top-0 z-10">
          <div className="flex items-center justify-between w-full">
            <div>
              <h1 className="text-3xl font-playfair text-charcoal flex items-center gap-3">
                Price Drop Alerts
              </h1>
              <p className="text-muted text-sm font-dm mt-1">
                {alerts.filter(a => a.status !== "triggered").length} watching · {alerts.filter(a => a.status === "triggered").length} triggered
              </p>
            </div>
            <button
              onClick={() => handleCheck()}
              disabled={checking !== null || alerts.length === 0}
              className="px-4 py-2 border border-border-custom rounded-xl font-dm text-sm font-bold flex items-center gap-2 hover:bg-cream transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <RefreshCw size={14} className={checking === "all" ? "animate-spin" : ""} />
              {checking === "all" ? "Checking..." : "Check All Prices"}
            </button>
          </div>
        </header>

        {/* Stats Row */}
        <div className="px-4 sm:px-6 py-4 grid grid-cols-1 sm:grid-cols-3 gap-4 border-b border-border-custom bg-surface">
            <div className="bg-warm-gold/10 p-4 rounded-xl flex items-center gap-4">
                <div className="p-3 bg-white rounded-full shadow-sm text-warm-gold">
                    <Bell size={20} />
                </div>
                <div>
                    <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Active Alerts</p>
                    <p className="text-2xl font-bold text-warm-gold">{alerts.filter(a => a.status !== "triggered").length}</p>
                </div>
            </div>
            <div className="bg-forest/10 p-4 rounded-xl flex items-center gap-4">
                <div className="p-3 bg-white rounded-full shadow-sm text-forest">
                    <TrendingDown size={20} />
                </div>
                <div>
                    <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Potential Savings</p>
                    <p className="text-2xl font-bold text-forest">
                      {formatInr(alerts.reduce((acc, a) => acc + (a.potential_saving_inr || 0), 0))}
                    </p>
                </div>
            </div>
            <div className="bg-charcoal/5 p-4 rounded-xl flex items-center gap-4">
                <div className="p-3 bg-white rounded-full shadow-sm text-charcoal">
                    <Star size={20} />
                </div>
                <div>
                    <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Triggered</p>
                    <p className="text-2xl font-bold text-charcoal">{alerts.filter(a => a.status === "triggered").length}</p>
                </div>
            </div>
        </div>

        {/* List Board */}
        <main className="flex-1 p-4 sm:p-6 bg-cream">
          <div className="max-w-5xl">
            {!emailConfigured && (
              <p className="mb-4 rounded-xl border border-warm-gold/30 bg-warm-gold/10 px-4 py-3 text-sm font-dm text-charcoal">
                Email alerts are currently unavailable. Price drops will still appear in your notifications.
              </p>
            )}
            {(checking || checkMessage) && (
              <p role="status" className="mb-4 rounded-xl border border-border-custom bg-white px-4 py-3 text-sm font-dm text-charcoal">
                {checking ? "Fetching current prices from the listing sites. This can take a minute..." : checkMessage}
              </p>
            )}
            <h2 className="text-xs font-bold text-muted mb-4 uppercase tracking-wider">
              WATCHING ({alerts.length})
            </h2>

            {loading ? (
               <div className="flex justify-center mt-10"><div className="animate-spin rounded-full h-8 w-8 border-b-2 border-forest"></div></div>
            ) : alerts.length === 0 ? (
               <div className="text-center py-10 bg-white border border-border-custom rounded-xl">
                 <p className="text-muted font-dm">You are not watching any properties yet.</p>
               </div>
            ) : (
              <div className="flex flex-col gap-4 pb-20">
                {alerts.map((alert) => (
                  <div key={alert.id} className="bg-white border border-border-custom rounded-xl overflow-hidden hover:shadow-sm transition-shadow">
                    
                    {/* Top Row */}
                    <div className="p-4 flex gap-4">
                      {/* Image */}
                      <div className="w-16 h-16 rounded-lg overflow-hidden shrink-0 bg-sand">
                        <img src={alert.image} alt={alert.title} className="w-full h-full object-cover" />
                      </div>
                      
                      {/* Details & Columns */}
                      <div className="flex-1 flex flex-col md:flex-row gap-4 justify-between">
                        {/* Title & Loc */}
                        <div className="flex-1 min-w-[200px]">
                          <Link href={`/property/${alert.property_id}`} className="hover:underline">
                            <h3 className="font-bold font-dm text-charcoal text-sm leading-tight">{alert.title}</h3>
                          </Link>
                          <p className="text-muted text-xs font-dm mt-0.5 flex items-center gap-1">
                            <MapPin size={10} /> {alert.location} · {alert.type}
                          </p>
                        </div>
                        
                        {/* Listed At */}
                        <div className="flex-1 min-w-[100px]">
                          <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Current Price</p>
                          <p className="font-bold text-charcoal text-sm">{alert.currentPrice}</p>
                          <p className="text-[10px] text-muted font-dm mt-0.5">Added at {alert.price}</p>
                        </div>
                        
                        {/* Alert Target */}
                        <div className="flex-1 min-w-[100px]">
                          <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Alert Target</p>
                          <div className="flex items-center gap-1">
                            <p className="font-bold text-warm-gold text-sm">{alert.alertTarget}</p>
                            <select 
                              value={alert.target_percentage}
                              onChange={(e) => handleUpdateTarget(alert.id, Number(e.target.value))}
                              className="text-xs bg-transparent border-none text-muted cursor-pointer hover:text-charcoal focus:ring-0 p-0"
                            >
                              <option value={5}>5%</option>
                              <option value={10}>10%</option>
                              <option value={15}>15%</option>
                              <option value={20}>20%</option>
                            </select>
                          </div>
                        </div>
                        
                        {/* Save */}
                        <div className="flex-1 min-w-[120px]">
                          <p className="text-[10px] font-bold text-muted uppercase tracking-wider mb-1">Save</p>
                          <p className="font-bold text-forest text-sm">{alert.saveAmount}</p>
                        </div>
                        
                        {/* Action Pill */}
                        <div className="shrink-0 flex items-start justify-end min-w-[100px]">
                          <div className={`flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold border ${alert.status === "triggered" ? "bg-forest/10 text-forest border-forest/20" : "bg-warm-gold/10 text-warm-gold border-warm-gold/20"}`}>
                            <Star size={12} fill="currentColor" /> {alert.status === "triggered" ? "Triggered" : "Watching"}
                          </div>
                        </div>
                      </div>
                    </div>
                    
                    {/* Bottom Row */}
                    <div className={`px-4 py-2 border-t flex items-center justify-between ${alert.status === "triggered" ? "bg-green-50 border-forest/20" : "bg-surface/50 border-border-custom"}`}>
                      <div className="flex items-center gap-2">
                        {alert.status === "triggered" ? (
                          <>
                            <TrendingDown size={14} className="text-forest" />
                            <span className="text-xs font-bold text-forest font-dm uppercase tracking-wider">Triggered</span>
                          </>
                        ) : (
                          <PriceTrend original={alert.original_price_inr} current={alert.current_price_inr} />
                        )}
                      </div>
                      
                      <div className="flex items-center gap-4 text-xs font-dm text-muted">
                        <button
                          onClick={() => setOpenHistory(openHistory === alert.id ? null : alert.id)}
                          aria-expanded={openHistory === alert.id}
                          className="flex items-center gap-1 hover:text-charcoal transition-colors"
                        >
                          <ChevronDown size={14} className={openHistory === alert.id ? "rotate-180" : ""} />
                          {alert.price_history.length} snapshot{alert.price_history.length === 1 ? "" : "s"}
                        </button>
                        <button
                          onClick={() => handleCheck(alert.id)}
                          disabled={checking !== null}
                          className="flex items-center gap-1 hover:text-charcoal transition-colors font-semibold disabled:opacity-50"
                        >
                          <RefreshCw size={14} className={checking === alert.id ? "animate-spin" : ""} />
                          {checking === alert.id ? "Checking..." : "Check now"}
                        </button>
                        <button 
                          onClick={() => handleDelete(alert.property_id)}
                          className="hover:text-red-500 transition-colors p-1" 
                          title="Remove alert"
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>

                    <div className="px-4 py-2 border-t border-border-custom text-[11px] font-dm text-muted flex flex-col gap-1">
                      <p>
                        {alert.last_refresh_at
                          ? `Source site last checked ${new Date(alert.last_refresh_at).toLocaleString()}`
                          : "Source site not checked yet"}
                        {alert.source_found === false && " · Listing not found there, showing the last saved price"}
                      </p>
                      {alert.status === "triggered" && alert.email_sent === true && <p>Alert email sent</p>}
                      {alert.status === "triggered" && alert.email_sent === false && alert.email_error && (
                        <p className="text-red-500">The alert email could not be delivered.</p>
                      )}
                      {openHistory === alert.id && (
                        alert.price_history.length === 0 ? (
                          <p>No price history recorded yet.</p>
                        ) : (
                          <ul>
                            {alert.price_history.map((snapshot, index) => (
                              <li key={index}>
                                {snapshot.at ? new Date(snapshot.at).toLocaleString() : "Unknown time"}: {snapshot.price}
                              </li>
                            ))}
                          </ul>
                        )
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </main>

        {/* Floating Action Button exactly like the screenshot */}
        <div className="fixed bottom-6 right-6 z-50">
          <button className="bg-forest text-white p-4 rounded-full shadow-lg hover:bg-forest-light transition-colors">
            <Sparkles className="w-6 h-6" />
          </button>
        </div>
      </div>
    </div>
    </MobileSidebarProvider>
  );
}
