/**
 * Location suggestions.
 *
 * A bundled list of popular Indian localities answers instantly, even when the
 * backend is asleep or the map service is down. Live results are added when they arrive.
 */
import { useEffect, useState } from "react";

const LOCALITIES: Record<string, string> = {
  Mumbai:
    "Andheri East,Andheri West,Bandra East,Bandra West,Bhandup,Borivali East,Borivali West,Byculla,Chandivali,Chembur,Colaba,Dadar,Dahisar,Ghatkopar East,Ghatkopar West,Goregaon East,Goregaon West,Jogeshwari,Juhu,Kandivali East,Kandivali West,Khar West,Kurla,Lower Parel,Mahim,Malad East,Malad West,Matunga,Mulund East,Mulund West,Powai,Prabhadevi,Santacruz East,Santacruz West,Sion,Vikhroli,Vile Parle East,Vile Parle West,Wadala,Worli",
  Thane: "Ghodbunder Road,Hiranandani Estate,Majiwada,Kolshet Road,Naupada,Dombivli,Kalyan,Mira Road",
  "Navi Mumbai": "Airoli,Belapur,Ghansoli,Kharghar,Nerul,Panvel,Seawoods,Vashi,Kopar Khairane,Ulwe",
  Pune:
    "Aundh,Balewadi,Baner,Hadapsar,Hinjewadi,Kalyani Nagar,Kharadi,Koregaon Park,Kothrud,Magarpatta,Pimple Saudagar,Viman Nagar,Wagholi,Wakad",
  Bangalore:
    "Banashankari,Bellandur,BTM Layout,Electronic City,Hebbal,HSR Layout,Indiranagar,Jayanagar,JP Nagar,Koramangala,Malleshwaram,Marathahalli,Rajajinagar,Sarjapur Road,Whitefield,Yelahanka",
  "Delhi NCR": "Dwarka,Greater Kailash,Hauz Khas,Janakpuri,Karol Bagh,Lajpat Nagar,Rohini,Saket,Vasant Kunj",
  Gurgaon: "DLF Phase 1,DLF Phase 3,Golf Course Road,Sector 56,Sector 57,Sohna Road",
  Noida: "Sector 50,Sector 62,Sector 75,Sector 137,Greater Noida West",
  Hyderabad: "Banjara Hills,Gachibowli,HITEC City,Jubilee Hills,Kondapur,Kukatpally,Madhapur,Manikonda,Miyapur",
  Chennai: "Adyar,Anna Nagar,OMR,Porur,T Nagar,Tambaram,Velachery",
  Kolkata: "Ballygunge,New Town,Salt Lake,Behala,Rajarhat",
  Ahmedabad: "Bopal,Prahlad Nagar,Satellite,SG Highway,Vastrapur",
};

const OTHER_CITIES = "Jaipur,Lucknow,Indore,Chandigarh,Kochi,Coimbatore,Nagpur,Nashik,Surat,Vadodara,Bhopal,Goa";

const ALL_LOCATIONS: string[] = [
  ...Object.keys(LOCALITIES),
  ...OTHER_CITIES.split(","),
  ...Object.entries(LOCALITIES).flatMap(([city, names]) => names.split(",").map((name) => `${name}, ${city}`)),
];

const MAX_RESULTS = 8;
const DEBOUNCE_MS = 300;
const TIMEOUT_MS = 8000;
const remoteCache = new Map<string, string[]>();

export function searchLocalLocations(query: string): string[] {
  const q = query.trim().toLowerCase();
  if (q.length < 2) return [];
  // 0: name starts with the query, 1: a later word does, 2: match anywhere.
  const rank = (name: string) => {
    const lower = name.toLowerCase();
    if (lower.startsWith(q)) return 0;
    if (lower.includes(` ${q}`)) return 1;
    return lower.includes(q) ? 2 : 3;
  };
  return ALL_LOCATIONS.filter((name) => rank(name) < 3)
    .sort((a, b) => rank(a) - rank(b))
    .slice(0, MAX_RESULTS);
}

function merge(first: string[], second: string[]): string[] {
  const seen = new Set<string>();
  return [...first, ...second]
    .filter((name) => {
      const key = name.toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, MAX_RESULTS);
}

export function useLocationSuggestions(query: string, enabled: boolean) {
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    const q = query.trim();
    if (!enabled || q.length < 2) {
      setSuggestions([]);
      setLoading(false);
      return;
    }

    const local = searchLocalLocations(q);
    const key = q.toLowerCase();
    const cached = remoteCache.get(key);
    setSuggestions(merge(local, cached || []));
    if (cached) {
      setLoading(false);
      return;
    }

    // Aborting on each keystroke stops an older, slower reply overwriting a newer one.
    const controller = new AbortController();
    let stale = false;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    setLoading(true);

    const debounce = setTimeout(async () => {
      timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
      try {
        const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:10000";
        const res = await fetch(`${apiUrl}/api/locations/autocomplete?q=${encodeURIComponent(q)}`, {
          signal: controller.signal,
        });
        const json = res.ok ? await res.json() : [];
        if (stale || !Array.isArray(json)) return;
        if (json.length > 0) remoteCache.set(key, json);
        setSuggestions(merge(local, json));
      } catch {
        // The local matches are already showing.
      } finally {
        clearTimeout(timeout);
        if (!stale) setLoading(false);
      }
    }, DEBOUNCE_MS);

    return () => {
      stale = true;
      clearTimeout(debounce);
      clearTimeout(timeout);
      controller.abort();
    };
  }, [query, enabled]);

  return { suggestions, loading };
}
