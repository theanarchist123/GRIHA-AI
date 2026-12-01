"use client";

import { motion, AnimatePresence } from "framer-motion";
import { DashboardSidebar, DashboardTopBar, MobileSidebarProvider, type DashboardSearchFilters } from "@/components/shared/Navbar";
import { PropertyCard } from "@/components/shared/PropertyCard";
import { SkeletonCard } from "@/components/shared/LoadingState";
import { useEffect, useMemo, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { formatPrice } from "@/lib/utils";
import type { Property } from "@/lib/mockData";
import { STATIC_IMAGES } from "@/lib/unsplash";
import {
  Home,
  Eye,
  MessageSquare,
  FileCheck,
  Clock,
  Search,
  Scale,
  AlertTriangle,
  FileText,
  Bell,
  CheckCircle,
  ArrowRight,
  Calendar,
} from "lucide-react";
import Link from "next/link";
import { useUser } from "@clerk/nextjs";
import { buildWebSocketUrl } from "@/lib/api";
import { readCache, writeCache } from "@/lib/local-cache";

const ACTIVITY_ICONS: Record<string, { icon: typeof Home; color: string }> = {
  match: { icon: Home, color: "bg-forest text-white" },
  negotiation: { icon: MessageSquare, color: "bg-warm-gold text-white" },
  legal: { icon: Scale, color: "bg-blue-500 text-white" },
  document: { icon: FileText, color: "bg-muted text-white" },
  alert: { icon: AlertTriangle, color: "bg-orange-500 text-white" },
  system: { icon: CheckCircle, color: "bg-charcoal text-white" },
};

function buildCardSummaryFromRaw(raw: any): string {
  const bhk = typeof raw?.bhk === "string" ? raw.bhk : "Home";
  const apartmentName = raw?.apartment_name || raw?.apartmentName || raw?.title || "this project";
  const locality = raw?.locality || raw?.city || "selected locality";
  const rent = Number(raw?.price || 0);
  const source = raw?.source_platform || raw?.sourcePlatform || "listing source";
  const totalFlats = Number(raw?.total_flats_available || raw?.totalFlatsAvailable || 0);
  if (rent > 0) {
    const availability = totalFlats > 0 ? ` About ${totalFlats}+ similar flats are currently listed.` : "";
    return `${bhk} in ${apartmentName}, ${locality} at approximately INR ${Math.round(rent).toLocaleString("en-IN")}/month.${availability} Source: ${source}.`;
  }
  return `${bhk} listing in ${locality}. Verify current asking rent and source listing details before shortlisting.`;
}

function deriveApartmentName(raw: any): string | undefined {
  const explicit = raw?.apartment_name || raw?.apartmentName;
  if (typeof explicit === "string" && explicit.trim().length > 2) {
    // Clean leading prepositions
    let cleaned = explicit.trim().replace(/^(?:in|at|near|of)\s+/i, "").trim();
    // Strip trailing comma fragments
    cleaned = cleaned.split(",")[0].trim();
    if (cleaned.length >= 3) return cleaned;
  }

  // Also clean the title field — if it's a proper project name, use it
  const rawTitle = typeof raw?.title === "string" ? raw.title.trim() : "";
  if (rawTitle) {
    let titleCleaned = rawTitle.replace(/^(?:in|at|near|of)\s+/i, "").trim();
    titleCleaned = titleCleaned.split(",")[0].trim();
    const genericListing = /(verified|flat|flats|rent|sale|properties|apartments|listings|is available|price range|bhk)/i.test(titleCleaned);
    if (!genericListing && titleCleaned.length >= 4) {
      return titleCleaned;
    }
  }

  const description = `${raw?.description || ""} ${raw?.ai_card_summary || raw?.aiCardSummary || ""}`;
  const patterns = [
    /(?:apartment|project|society)\s+(?:at|in)\s+([A-Za-z][A-Za-z0-9&'\-., ]{3,80})/i,
    /(?:at|in)\s+([A-Za-z][A-Za-z0-9&'\-., ]{3,80})/i,
  ];

  for (const pattern of patterns) {
    const match = description.match(pattern);
    if (!match?.[1]) continue;
    const candidate = match[1].split(",")[0].split(" for ")[0].split(" with ")[0].split(" near ")[0].trim();
    const lowered = candidate.toLowerCase();
    const invalid = ["is available", "price range", "for rent", "for sale", "verified flats", "listings"]; 
    if (invalid.some((phrase) => lowered.includes(phrase))) {
      continue;
    }
    // Skip if it's just the locality name
    const locality = (raw?.locality || "").toLowerCase();
    const city = (raw?.city || "").toLowerCase();
    if (lowered === locality || lowered === city) continue;

    if (candidate.length >= 4) {
      return candidate;
    }
  }

  return undefined;
}

function isGenericListingTitle(value: string | undefined): boolean {
  if (!value) return true;
  return /(flats?\s+for\s+rent|price\s+range|\bis\s+available\b|verified\s+\d+\+?\s*bhk\s*flats?|listings?|living\s+room\s+property|perfect\s+blend|semi\s+furnished\s+apartment)/i.test(value);
}

function isGenericCardInsight(value: string | undefined): boolean {
  if (!value) return true;
  return /(selected locality|verify current asking rent|live listing fetched from web index|primary details available)/i.test(value);
}

function deriveTotalFlats(raw: any): number | undefined {
  const explicit = Number(raw?.total_flats_available || raw?.totalFlatsAvailable || 0);
  if (explicit > 0) return explicit;

  const title = String(raw?.title || "");
  const match = title.match(/(\d{1,4})\+?\s*(?:verified\s*)?(?:flat|flats|properties|units|homes)/i);
  if (!match?.[1]) return undefined;

  const parsed = Number(match[1]);
  return parsed > 0 ? parsed : undefined;
}

export default function DashboardPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [topMatches, setTopMatches] = useState<Property[]>([]);
  const [pipelineData, setPipelineData] = useState<any>(null);
  const [recentActivity, setRecentActivity] = useState<any[]>([]);
  const [upcomingVisits, setUpcomingVisits] = useState(0);
  const [loading, setLoading] = useState(true);
  const [searchProgress, setSearchProgress] = useState(0);
  const [searchNotice, setSearchNotice] = useState<string>("");
  const [loadError, setLoadError] = useState(false);
  const [slowServer, setSlowServer] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [reloadCount, setReloadCount] = useState(0);
  const [scraping, setScraping] = useState(false);
  const [scrapeProgress, setScrapeProgress] = useState(0);
  const [scrapeStatus, setScrapeStatus] = useState("");
  const [scrapeFound, setScrapeFound] = useState(0);
  const [liveProperties, setLiveProperties] = useState<Property[]>([]);

  const { user, isLoaded } = useUser();
  const userEmail = user?.primaryEmailAddress?.emailAddress;

  const [savedPipelineIds, setSavedPipelineIds] = useState<Set<string>>(new Set());
  const [savedAlertIds, setSavedAlertIds] = useState<Set<string>>(new Set());

  const initialFilters = useMemo<DashboardSearchFilters>(() => {
    return {
      location: searchParams.get("location") || "",
      bhk: searchParams.get("bhk") || "Any BHK",
      gated: searchParams.get("gated") === "true",
      pet: searchParams.get("pet") === "true",
      parking: searchParams.get("parking") === "true",
    };
  }, [searchParams]);

  const [filters, setFilters] = useState<DashboardSearchFilters>(initialFilters);

  const resolveId = (raw: any, index: number): string => {
    const direct = raw?.id ?? raw?._id;
    if (typeof direct === "string") return direct;
    if (direct && typeof direct === "object" && typeof direct.$oid === "string") return direct.$oid;
    if (typeof raw?.external_id === "string") return raw.external_id;
    return `prop-${index}`;
  };

  useEffect(() => {
    setFilters(initialFilters);
  }, [initialFilters]);

  const normalizeProperty = (raw: any, index: number): Property => {
    const apartmentName = deriveApartmentName(raw);

    const rawFlags = Array.isArray(raw?.photoRedFlags)
      ? raw.photoRedFlags
      : Array.isArray(raw?.photo_red_flags)
        ? raw.photo_red_flags
        : [];

    const legal = raw?.legalStatus || raw?.legal_status || "caution";
    const legalStatus = legal === "clean" || legal === "high_risk" ? legal : "caution";

    const images = Array.isArray(raw?.images) && raw.images.length > 0
      ? raw.images
      : [STATIC_IMAGES.apartment1];

    return {
      id: resolveId(raw, index),
      title: apartmentName || (isGenericListingTitle(raw?.title) ? undefined : raw?.title) || undefined,
      apartmentName,
      totalFlatsAvailable: deriveTotalFlats(raw),
      sourcePlatform: raw?.source_platform || raw?.sourcePlatform || undefined,
      sourceUrl: raw?.source_url || raw?.sourceUrl || undefined,
      address: raw?.address || raw?.title || "Address unavailable",
      locality: raw?.locality || raw?.city || "Unknown locality",
      city: raw?.city || "Unknown city",
      price: Number(raw?.price || 0),
      priceType: "rent",
      size: Number(raw?.size || raw?.size_sqft || 0),
      bhk: typeof raw?.bhk === "string" ? raw.bhk : String(raw?.bhk || "N/A"),
      floor: raw?.floor || "Floor not provided",
      bathrooms: Number(raw?.bathrooms || 0) || undefined,
      balconies: Number(raw?.balconies || 0) || undefined,
      furnishing: raw?.furnishing || raw?.furnished_status || "Not specified",
      amenities: Array.isArray(raw?.amenities) ? raw.amenities : [],
      matchScore: Number(raw?.matchScore || raw?.match_score || Math.max(55, 90 - rawFlags.length * 8)),
      legalStatus,
      photoRedFlags: rawFlags,
      aiInsight: isGenericCardInsight(raw?.ai_card_summary || raw?.aiCardSummary || raw?.aiInsight)
        ? buildCardSummaryFromRaw(raw)
        : (raw?.ai_card_summary || raw?.aiCardSummary || raw?.aiInsight),
      aiDetailOverview: raw?.ai_detail_overview || raw?.aiDetailOverview || undefined,
      aiLocationInsights: raw?.ai_location_insights || raw?.aiLocationInsights || undefined,
      aiInvestmentOutlook: raw?.ai_investment_outlook || raw?.aiInvestmentOutlook || undefined,
      aiNegotiationTips: raw?.ai_negotiation_tips || raw?.aiNegotiationTips || undefined,
      aiHighlights: Array.isArray(raw?.ai_highlights)
        ? raw.ai_highlights
        : Array.isArray(raw?.aiHighlights)
          ? raw.aiHighlights
          : [],
      aiWatchouts: Array.isArray(raw?.ai_watchouts)
        ? raw.ai_watchouts
        : Array.isArray(raw?.aiWatchouts)
          ? raw.aiWatchouts
          : rawFlags,
      daysListed: Number(raw?.daysListed || raw?.listed_days_ago || 0),
      images,
    };
  };

  const startScraping = (location: string, bhk: string) => {
    if (scraping) return;

    setScraping(true);
    setScrapeProgress(0);
    setScrapeStatus("🔗 Connecting to scraper agent...");
    setScrapeFound(0);
    setLiveProperties([]);
    setLoading(false);

    const clientId = Math.random().toString(36).substring(7);
    const ws = new WebSocket(buildWebSocketUrl(`/api/ws/scrape-progress/${clientId}`));

    ws.onopen = () => {
      setScrapeStatus("🔍 Connected! Starting live property search...");
      ws.send(JSON.stringify({ action: "start_scraping", location, bhk, clerk_id: user?.id }));
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.progress !== undefined) setScrapeProgress(data.progress);
        if (data.status) setScrapeStatus(data.status);
        if (data.found_count !== undefined) setScrapeFound(data.found_count);

        // Live-stream: append new property card immediately
        if (data.new_property) {
          const normalized = normalizeProperty(data.new_property, Date.now());
          setLiveProperties((prev) => {
            // Deduplicate by id
            if (prev.some((p) => p.id === normalized.id)) return prev;
            return [normalized, ...prev];
          });
        }

        if (data.progress >= 100) {
          setTimeout(() => {
            setScraping(false);
            setScrapeProgress(0);
            setLiveProperties([]);
            setFilters((prev) => ({ ...prev, _refresh: Date.now() } as any));
          }, 1500);
        }
      } catch { /* ignore */ }
    };

    ws.onerror = () => {
      setScrapeStatus("❌ Connection error. Make sure the backend is running on port 8000.");
      setTimeout(() => setScraping(false), 4000);
    };

    ws.onclose = () => {
      setScraping((current) => {
        if (current) {
          setScrapeStatus("Connection closed.");
          setTimeout(() => setScraping(false), 2000);
        }
        return current;
      });
    };
  };

  const handleStartScrape = () => {
    if (!filters.location) return;
    startScraping(filters.location, filters.bhk || "Any BHK");
  };

  useEffect(() => {
    if (!isLoaded || !user?.id) return;
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:10000";
    const email = user.primaryEmailAddress?.emailAddress || `${user.id}@clerk.local`;
    fetch(`${apiUrl}/api/auth/sync-user`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        clerk_id: user.id,
        email,
        first_name: user.firstName,
        last_name: user.lastName,
      }),
    }).catch(() => {});
  }, [isLoaded, user?.id, user?.primaryEmailAddress?.emailAddress, user?.firstName, user?.lastName]);

  useEffect(() => {
    if (!isLoaded) return;

    let progressTimer: ReturnType<typeof setInterval> | null = null;
    let isCancelled = false;
    const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:10000";
    const userId = user?.id || "guest";

    const params = new URLSearchParams();
    if (filters.location) params.set("location", filters.location);
    if (filters.bhk && filters.bhk !== "Any BHK") params.set("bhk", filters.bhk);
    if (filters.gated) params.set("gated", "true");
    if (filters.pet) params.set("pet", "true");
    if (filters.parking) params.set("parking", "true");
    const hasActiveFilters = params.toString() !== "";
    const listingsKey = `listings:${params.toString()}`;

    // Retries network errors and the 502/503/504 a waking server can return.
    const fetchJson = async (url: string) => {
      for (let attempt = 1; ; attempt++) {
        let res: Response | null = null;
        try {
          res = await fetch(url);
        } catch (err) {
          if (attempt >= 3) throw err;
        }
        if (res?.ok) return res.json();
        if (res && (attempt >= 3 || ![502, 503, 504].includes(res.status))) {
          throw new Error(`Request failed (${res.status})`);
        }
        await new Promise((resolve) => setTimeout(resolve, attempt * 2000));
      }
    };

    const applyPipeline = (data: any) => {
      setPipelineData(data);
      const ids = new Set<string>();
      Object.values(data).forEach((arr: any) => arr.forEach((item: any) => ids.add(item.property_id)));
      setSavedPipelineIds(ids);
    };
    const applyAlerts = (data: any[]) => setSavedAlertIds(new Set(data.map((item: any) => item.property_id)));
    const applyVisits = (data: any[]) =>
      setUpcomingVisits(data.filter((v: any) => v.status === "scheduled").length);

    // Each section shows its last-seen data at once, then updates as its own request returns.
    const loadSection = async (key: string, url: string, apply: (data: any) => void) => {
      const cached = readCache<any>(userId, key);
      if (cached) apply(cached);
      try {
        const json = await fetchJson(url);
        if (isCancelled || !json.data) return;
        apply(json.data);
        writeCache(userId, key, json.data);
      } catch (e) {
        console.error(`Failed to load ${key}:`, e);
      }
    };

    if (user?.id) {
      loadSection("activity", `${apiUrl}/api/activity/?clerk_id=${encodeURIComponent(user.id)}`, (data) =>
        setRecentActivity(Array.isArray(data) ? data : [])
      );
    } else {
      setRecentActivity([]);
    }

    if (userEmail) {
      const query = `user_email=${encodeURIComponent(userEmail)}`;
      loadSection("pipeline", `${apiUrl}/api/pipeline/?${query}`, applyPipeline);
      loadSection("alerts", `${apiUrl}/api/alerts/?${query}`, applyAlerts);
      loadSection("visits", `${apiUrl}/api/visits/?${query}`, applyVisits);
    }

    async function fetchListings() {
      const cached = readCache<any[]>(userId, listingsKey);
      const hasCached = Boolean(cached && cached.length > 0);

      setLoadError(false);
      setSlowServer(false);
      setSearchNotice("");
      setTopMatches(hasCached ? cached!.map(normalizeProperty) : []);
      setLoading(!hasCached);
      setRefreshing(true);
      setSearchProgress(12);
      progressTimer = setInterval(() => {
        setSearchProgress((prev) => (prev >= 90 ? prev : prev + 9));
      }, 160);
      const slowTimer = setTimeout(() => {
        if (!isCancelled) setSlowServer(true);
      }, 5000);

      try {
        let apiProperties: any[] = [];

        if (hasActiveFilters) {
          const searchParamsWithUser = new URLSearchParams(params);
          if (user?.id) searchParamsWithUser.set("clerk_id", user.id);
          const searchJson = await fetchJson(`${apiUrl}/api/properties/search?${searchParamsWithUser.toString()}`);
          apiProperties = Array.isArray(searchJson.results)
            ? searchJson.results
            : Array.isArray(searchJson.data)
              ? searchJson.data
              : [];

          if (!isCancelled && searchJson?.meta?.fallback_applied && searchJson?.meta?.requested_bhk && filters.location) {
            setSearchNotice(
              `No exact ${searchJson.meta.requested_bhk} listings found in ${filters.location}. Showing currently available homes in this location.`
            );
          }
        } else if (user?.id) {
          const myJson = await fetchJson(`${apiUrl}/api/properties/my-matches?clerk_id=${encodeURIComponent(user.id)}`);
          apiProperties = Array.isArray(myJson.data) ? myJson.data : [];
        }

        if (isCancelled) return;
        setTopMatches(apiProperties.map(normalizeProperty));
        writeCache(userId, listingsKey, apiProperties);

        // AUTO-TRIGGER SCRAPING when the server confirms there are no results for a location.
        if (apiProperties.length === 0 && filters.location && !(filters as any)._refresh) {
          startScraping(filters.location, filters.bhk || "Any BHK");
        }
      } catch (e) {
        console.error("Failed to fetch dashboard data:", e);
        if (!isCancelled) setLoadError(true);
      } finally {
        clearTimeout(slowTimer);
        if (progressTimer) {
          clearInterval(progressTimer);
          progressTimer = null;
        }
        if (!isCancelled) {
          setSlowServer(false);
          setRefreshing(false);
          setLoading(false);
          setSearchProgress(0);
        }
      }
    }

    fetchListings();

    return () => {
      isCancelled = true;
      if (progressTimer) {
        clearInterval(progressTimer);
      }
    };
  }, [filters, isLoaded, user?.id, userEmail, reloadCount]);

  const handleApplyFilters = (nextFilters: DashboardSearchFilters) => {
    setFilters(nextFilters);

    const params = new URLSearchParams();
    if (nextFilters.location) params.set("location", nextFilters.location);
    if (nextFilters.bhk && nextFilters.bhk !== "Any BHK") params.set("bhk", nextFilters.bhk);
    if (nextFilters.gated) params.set("gated", "true");
    if (nextFilters.pet) params.set("pet", "true");
    if (nextFilters.parking) params.set("parking", "true");

    router.replace(params.toString() ? `/dashboard?${params.toString()}` : "/dashboard");
  };



  return (
    <MobileSidebarProvider>
    <div className="min-h-screen bg-cream">
      <DashboardSidebar />

      <div className="lg:ml-[260px] xl:mr-[300px]">
        <DashboardTopBar filters={filters} onApplyFilters={handleApplyFilters} />

        <div className="p-6 space-y-8">
          {/* Today's Top Matches */}
          <section>
            <div className="flex items-center justify-between mb-4">
              <h2 className="font-playfair text-2xl text-charcoal">Today&apos;s Top Matches</h2>
              <Link
                href={`/compare?ids=${topMatches.slice(0, 3).map((p) => p.id).join(",")}`}
                className="text-sm text-forest font-dm hover:underline flex items-center gap-1"
              >
                Compare All <ArrowRight className="w-4 h-4" />
              </Link>
            </div>
            {!loading && searchNotice && (
              <div className="mb-3 rounded-lg border border-warm-gold/30 bg-warm-gold/10 px-3 py-2 text-xs font-dm text-charcoal">
                {searchNotice}
              </div>
            )}
            {loading && (
              <div className="mb-4">
                <div className="w-full h-1.5 bg-sand rounded-full overflow-hidden">
                  <motion.div
                    className="h-full bg-forest"
                    animate={{ width: `${searchProgress}%` }}
                    transition={{ ease: "easeOut", duration: 0.2 }}
                  />
                </div>
                <p className="mt-2 text-xs font-dm text-muted">
                  Searching listings{filters.location ? ` in ${filters.location}` : ""}
                  {filters.bhk && filters.bhk !== "Any BHK" ? ` for ${filters.bhk}` : ""}...
                </p>
              </div>
            )}

            {refreshing && !loading && (
              <p role="status" className="mb-3 text-xs font-dm text-muted">
                {slowServer ? "Waking up the server. " : ""}Showing your last results while we update them...
              </p>
            )}
            {loading && slowServer && (
              <p role="status" className="mb-3 text-xs font-dm text-muted">
                The server is waking up. This can take about a minute.
              </p>
            )}
            {loadError && (
              <div role="alert" className="mb-3 flex items-center justify-between gap-3 rounded-lg border border-warm-gold/30 bg-warm-gold/10 px-3 py-2 text-xs font-dm text-charcoal">
                <span>
                  {topMatches.length > 0
                    ? "Could not update listings. These are your last saved results."
                    : "Could not load listings."}
                </span>
                <button onClick={() => setReloadCount((n) => n + 1)} className="font-semibold text-forest hover:underline shrink-0">
                  Retry
                </button>
              </div>
            )}

            {/* Inline Scraping Progress */}
            {scraping && (
              <div className="mb-4 bg-surface border border-forest/20 rounded-xl p-4">
                <div className="flex items-center gap-3 mb-2">
                  <Search className="w-4 h-4 text-forest animate-pulse" />
                  <span className="text-sm font-dm font-semibold text-charcoal">Live Search in Progress</span>
                  <span className="text-xs font-dm text-muted ml-auto">{scrapeProgress}%</span>
                </div>
                <div className="w-full h-1.5 bg-sand rounded-full overflow-hidden mb-2">
                  <motion.div className="h-full bg-forest" animate={{ width: `${scrapeProgress}%` }} transition={{ ease: "easeOut", duration: 0.3 }} />
                </div>
                <div className="flex items-center justify-between">
                  <p className="text-xs font-dm text-muted">{scrapeStatus}</p>
                  {scrapeFound > 0 && (
                    <span className="text-xs font-dm font-bold text-forest bg-forest/10 px-2.5 py-0.5 rounded-full">
                      {scrapeFound} found so far
                    </span>
                  )}
                </div>
              </div>
            )}

            <div className="flex gap-4 sm:gap-6 overflow-x-auto pb-6 scrollbar-thin snap-x snap-mandatory -mx-2 px-2">
              {loading && Array.from({ length: 4 }).map((_, i) => (
                <SkeletonCard key={`skeleton-${i}`} className="w-[280px] sm:w-[335px] shrink-0 snap-start" />
              ))}

              {/* Live-streamed cards during scraping */}
              {scraping && liveProperties.length === 0 && (
                  Array.from({ length: 2 }).map((_, i) => (
                    <SkeletonCard key={`scrape-skeleton-${i}`} className="w-[280px] sm:w-[335px] shrink-0 snap-start" />
                ))
              )}
              <AnimatePresence>
                {scraping && liveProperties.map((property, i) => (
                  <motion.div
                    key={`live-${property.id}`}
                    initial={{ opacity: 0, y: 40, scale: 0.95 }}
                    animate={{ opacity: 1, y: 0, scale: 1 }}
                    exit={{ opacity: 0, scale: 0.9 }}
                    transition={{ duration: 0.4, ease: "easeOut" }}
                    className="shrink-0 snap-start relative"
                  >
                    <div className="absolute -top-2 -right-2 z-10 bg-forest text-white text-[10px] font-bold px-2 py-0.5 rounded-full shadow-sm">
                      NEW
                    </div>
                    <PropertyCard
                      property={property}
                      isSavedToPipeline={savedPipelineIds.has(property.id)}
                      isSavedToAlerts={savedAlertIds.has(property.id)}
                    />
                  </motion.div>
                ))}
              </AnimatePresence>

              {!loading && !scraping && !loadError && topMatches.length === 0 && (
                <div className="flex flex-col items-center gap-4 p-8 border border-dashed border-border-custom rounded-xl w-full text-center">
                  <Search className="w-8 h-8 text-muted" />
                  <div>
                    <p className="text-sm font-dm font-semibold text-charcoal">
                      {filters.location
                        ? `No properties found in ${filters.location}`
                        : "Start searching to see the listings"}
                    </p>
                    <p className="text-xs font-dm text-muted mt-1">
                      {filters.location
                        ? "Click below to scrape live listings from MagicBricks, 99acres, Housing.com & NoBroker"
                        : "Enter a city, locality, or BHK in the search bar above to see your personalized matches here."}
                    </p>
                  </div>
                  {filters.location && (
                    <button
                      onClick={handleStartScrape}
                      className="px-6 py-2.5 bg-forest text-white text-sm font-semibold rounded-xl hover:bg-forest-light transition-colors shadow-sm flex items-center gap-2"
                    >
                      <Search className="w-4 h-4" />
                      Scrape Live from Property Sites
                    </button>
                  )}
                </div>
              )}
              {!loading && topMatches.map((property, i) => (
                <motion.div
                  key={property.id}
                  initial={{ opacity: 0, x: 40 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: i * 0.1, duration: 0.4 }}
                  className="shrink-0 snap-start"
                >
                  <PropertyCard 
                    property={property} 
                    isSavedToPipeline={savedPipelineIds.has(property.id)}
                    isSavedToAlerts={savedAlertIds.has(property.id)}
                  />
                </motion.div>
              ))}
            </div>
          </section>

          {/* Quick Glance */}
          <section id="pipeline">
            <h2 className="font-playfair text-2xl text-charcoal mb-4">Quick Glance</h2>
            {!loading && (
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4 sm:gap-6">
                <div className="bg-surface rounded-xl border border-border-custom p-6 flex flex-col items-center justify-center text-center">
                  <div className="w-12 h-12 bg-forest/10 rounded-full flex items-center justify-center mb-4">
                    <CheckCircle className="w-6 h-6 text-forest" />
                  </div>
                  <h3 className="font-dm font-bold text-3xl text-charcoal mb-1">{savedPipelineIds.size}</h3>
                  <p className="font-dm text-muted text-sm">Listings Saved to Pipeline</p>
                </div>
                <div className="bg-surface rounded-xl border border-border-custom p-6 flex flex-col items-center justify-center text-center">
                  <div className="w-12 h-12 bg-warm-gold/10 rounded-full flex items-center justify-center mb-4">
                    <MessageSquare className="w-6 h-6 text-warm-gold" />
                  </div>
                  <h3 className="font-dm font-bold text-3xl text-charcoal mb-1">{pipelineData?.negotiating?.length || 0}</h3>
                  <p className="font-dm text-muted text-sm">Active Negotiations</p>
                </div>
                <div className="bg-surface rounded-xl border border-border-custom p-6 flex flex-col items-center justify-center text-center">
                  <div className="w-12 h-12 bg-orange-500/10 rounded-full flex items-center justify-center mb-4">
                    <Bell className="w-6 h-6 text-orange-500" />
                  </div>
                  <h3 className="font-dm font-bold text-3xl text-charcoal mb-1">{savedAlertIds.size}</h3>
                  <p className="font-dm text-muted text-sm">Price Alerts Subscribed</p>
                </div>
                <Link href="/visits" className="bg-surface rounded-xl border border-border-custom p-6 flex flex-col items-center justify-center text-center hover:bg-cream transition-colors block">
                  <div className="w-12 h-12 bg-forest/10 rounded-full flex items-center justify-center mb-4">
                    <Calendar className="w-6 h-6 text-forest" />
                  </div>
                  <h3 className="font-dm font-bold text-3xl text-charcoal mb-1">{upcomingVisits}</h3>
                  <p className="font-dm text-muted text-sm">Upcoming Visits</p>
                </Link>
              </div>
            )}
          </section>
          {/* AI Activity Feed on mobile/tablet (< xl) */}
          <section className="xl:hidden">
            <div className="flex items-center justify-between mb-4">
              <h2 className="font-playfair text-2xl text-charcoal">What Griha AI did while you were away</h2>
              <Link href="/activity" className="text-sm text-forest font-dm hover:underline flex items-center gap-1">
                View All <ArrowRight className="w-4 h-4" />
              </Link>
            </div>
            <div className="bg-surface rounded-xl border border-border-custom p-3 space-y-1">
              {recentActivity.length === 0 && (
                <div className="text-center py-4 text-xs font-dm text-muted">
                  No recent activity yet. Start searching or saving properties to see updates here.
                </div>
              )}
              {recentActivity.slice(0, 6).map((item: any) => {
                const iconData = ACTIVITY_ICONS[item.type] || ACTIVITY_ICONS.system;
                const propName = item.property_name || item.propertyName;
                const actLabel = item.action_label || item.actionLabel;
                const actHref = item.action_href || item.actionHref;
                return (
                  <div key={`mob-${item.id}`} className="flex gap-3 p-2.5 rounded-lg hover:bg-cream transition-colors">
                    <div className={`w-8 h-8 rounded-full ${iconData.color} flex items-center justify-center shrink-0`}>
                      <iconData.icon className="w-4 h-4" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="text-xs font-dm font-semibold text-charcoal">{item.text}</p>
                      {propName && <p className="text-[10px] text-muted truncate">{propName}</p>}
                      <p className="text-[10px] text-muted mt-0.5">{item.timestamp}</p>
                    </div>
                    {actLabel && actHref && (
                      <Link href={actHref} className="text-[10px] text-forest font-semibold hover:underline shrink-0 self-center">
                        {actLabel}
                      </Link>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        </div>
      </div>

      {/* AI Activity Feed - Right Panel - desktop xl+ */}
      <div className="hidden xl:block fixed right-0 top-0 h-screen w-[300px] bg-surface border-l border-border-custom overflow-y-auto">
        <div className="p-4 border-b border-border-custom flex items-center justify-between">
          <h3 className="font-dm font-bold text-charcoal text-sm">What Griha AI did while you were away</h3>
          <Link href="/activity" className="text-[11px] text-forest font-dm font-semibold hover:underline shrink-0">
            All
          </Link>
        </div>
        <div className="p-3 space-y-1">
          {recentActivity.length === 0 && (
            <div className="text-center py-6 px-2 text-xs font-dm text-muted">
              No recent activity yet. Start searching or saving properties to see Griha AI&apos;s actions for your account.
            </div>
          )}
          {recentActivity.map((item: any, i) => {
            const iconData = ACTIVITY_ICONS[item.type] || ACTIVITY_ICONS.system;
            const propName = item.property_name || item.propertyName;
            const actLabel = item.action_label || item.actionLabel;
            const actHref = item.action_href || item.actionHref;
            return (
              <motion.div
                key={item.id}
                initial={{ opacity: 0, x: 10 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: i * 0.05 }}
                className="flex gap-3 p-2.5 rounded-lg hover:bg-cream transition-colors"
              >
                <div className={`w-8 h-8 rounded-full ${iconData.color} flex items-center justify-center shrink-0`}>
                  <iconData.icon className="w-4 h-4" />
                </div>
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-dm font-semibold text-charcoal">{item.text}</p>
                  {propName && (
                    <p className="text-[10px] text-muted truncate">{propName}</p>
                  )}
                  <p className="text-[10px] text-muted mt-0.5">{item.timestamp}</p>
                </div>
                {actLabel && actHref && (
                  <Link
                    href={actHref}
                    className="text-[10px] text-forest font-semibold hover:underline shrink-0 self-center"
                  >
                    {actLabel}
                  </Link>
                )}
              </motion.div>
            );
          })}
        </div>
      </div>
    </div>
    </MobileSidebarProvider>
  );
}
