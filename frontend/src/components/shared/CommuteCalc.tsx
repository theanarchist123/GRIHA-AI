"use client";

import { useState, useEffect } from "react";
import { Map, Car, Train, Loader2, ExternalLink } from "lucide-react";

import type { SelectedMarkerTarget } from "./MapInner";

interface CommuteCalcProps {
  propertyAddress: string;
  propertyLocality?: string;
  propertyCity: string;
  selectedDestination?: SelectedMarkerTarget | string;
}

export function CommuteCalc({ propertyAddress, propertyLocality, propertyCity, selectedDestination }: CommuteCalcProps) {
  const initialDestName = typeof selectedDestination === "string"
    ? selectedDestination
    : selectedDestination?.name || "";
  const [destination, setDestination] = useState(initialDestName);
  const [markerCoords, setMarkerCoords] = useState<{ lat?: number; lng?: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  // If the parent passes a new destination (e.g. from a map click), update the input box and coords
  useEffect(() => {
    if (!selectedDestination) return;
    if (typeof selectedDestination === "string") {
      setDestination(selectedDestination);
      setMarkerCoords(null);
    } else {
      setDestination(selectedDestination.name);
      setMarkerCoords({ lat: selectedDestination.lat, lng: selectedDestination.lng });
    }
    setResult(null);
    setError(null);
  }, [selectedDestination]);

  const calculateCommute = async () => {
    if (!destination.trim()) return;
    
    setLoading(true);
    setError(null);
    setResult(null);
    
    try {
      const originParts = [propertyAddress, propertyLocality, propertyCity]
        .map((p) => (p || "").trim())
        .filter(Boolean);
      const fullOrigin = Array.from(new Set(originParts)).join(", ");
      const params = new URLSearchParams({
        origin: fullOrigin,
        destination: destination.trim(),
      });
      if (propertyCity) params.set("city", propertyCity);
      if (propertyLocality) params.set("locality", propertyLocality);
      if (markerCoords && typeof markerCoords.lat === "number" && typeof markerCoords.lng === "number") {
        params.set("dest_lat", String(markerCoords.lat));
        params.set("dest_lon", String(markerCoords.lng));
      }

      const res = await fetch(`${process.env.NEXT_PUBLIC_API_URL || 'http://localhost:10000'}/api/properties/commute/calculate?${params.toString()}`);
      const json = await res.json();
      
      if (json.status === "success") {
        setResult(json.data);
      } else {
        setError(json.message || "Could not calculate commute.");
      }
    } catch (err) {
      setError("Network error. Please try again.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="bg-surface rounded-2xl border border-border-custom p-6">
      <h3 className="font-dm font-bold text-charcoal text-lg mb-5 flex items-center gap-2">
        <Map className="w-5 h-5 text-forest" />
        Commute Calculator
      </h3>
      
      <div className="mb-5">
        <label className="block text-xs font-dm font-semibold text-muted mb-2">Workplace or Frequent Destination</label>
        <div className="flex gap-3">
          <input
            id="commute-destination"
            name="commute-destination"
            type="text"
            value={destination}
            onChange={(e) => {
              setDestination(e.target.value);
              setMarkerCoords(null);
              // Old figures must not sit next to a different destination.
              setResult(null);
              setError(null);
            }}
            onKeyDown={(e) => e.key === "Enter" && calculateCommute()}
            placeholder="e.g. Bandra Kurla Complex or MG Road"
            className="flex-1 px-4 py-2.5 bg-cream border border-border-custom rounded-xl text-sm font-dm focus:outline-none focus:border-forest"
          />
          <button 
            onClick={calculateCommute}
            disabled={loading || !destination.trim()}
            className="px-5 py-2.5 bg-charcoal text-cream font-dm font-semibold rounded-xl hover:bg-charcoal/90 transition-colors disabled:opacity-50"
          >
            {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : "Calculate"}
          </button>
        </div>
        {error && <p className="text-xs text-danger font-dm mt-2">{error}</p>}
      </div>

      {result && (
        <div className="space-y-3">
          {/* Show what was actually measured, so a wrong match is easy to spot. */}
          <dl className="text-xs font-dm text-muted space-y-1">
            <div>
              <dt className="inline font-semibold">From: </dt>
              <dd className="inline">
                {result.origin?.label}
                {result.origin?.precision === "locality" && " (area only: this building isn't on the map)"}
              </dd>
            </div>
            <div>
              <dt className="inline font-semibold">To: </dt>
              <dd className="inline">{result.destination?.label}</dd>
            </div>
          </dl>
          {result.destination?.matched_by === "ai" && (
            <p className="text-xs font-dm text-charcoal bg-warm-gold/10 border border-warm-gold/30 rounded-lg px-3 py-2">
              AI helped rephrase your search. Check that the place above is the one you meant.
            </p>
          )}

          <div className="bg-cream rounded-xl p-4 border border-border-custom">
            <div className="flex items-center gap-2 mb-2 text-charcoal">
              <Car className="w-4 h-4" />
              <span className="text-sm font-dm font-bold">Driving</span>
            </div>
            {result.driving ? (
              <>
                <p className="text-2xl font-playfair text-forest">{result.driving.distance_km} km</p>
                <p className="text-xs font-dm text-muted mt-1">
                  About {result.driving.duration_mins} min without traffic. Expect longer at busy times.
                </p>
              </>
            ) : (
              <p className="text-sm font-dm text-muted">The route service is unavailable right now.</p>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {[
              { href: result.links?.driving, label: "Live traffic", Icon: Car },
              { href: result.links?.transit, label: "Public transit", Icon: Train },
            ].map(({ href, label, Icon }) =>
              href ? (
                <a
                  key={label}
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center justify-center gap-2 rounded-xl border border-border-custom px-3 py-2.5 text-sm font-dm font-semibold text-charcoal hover:bg-cream transition-colors"
                >
                  <Icon className="w-4 h-4" /> {label} on Google Maps <ExternalLink className="w-3 h-3" />
                </a>
              ) : null
            )}
          </div>
        </div>
      )}
    </div>
  );
}
