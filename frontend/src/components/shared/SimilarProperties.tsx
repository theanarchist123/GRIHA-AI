"use client";

import { useState, useEffect } from "react";
import { PropertyCard } from "./PropertyCard";
import { SkeletonCard } from "./LoadingState";
import type { Property } from "@/lib/mockData";
import { STATIC_IMAGES } from "@/lib/unsplash";

function normalizeSimilarProperty(raw: any, index: number): Property {
  const id =
    (typeof raw?.id === "string" && raw.id) ||
    (typeof raw?._id === "string" && raw._id) ||
    raw?._id?.$oid ||
    raw?.external_id ||
    `similar-${index}`;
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
  const bhk = typeof raw?.bhk === "string" ? raw.bhk : String(raw?.bhk || "N/A");
  const locality = raw?.locality || raw?.city || "Unknown locality";

  return {
    id,
    title: raw?.title || undefined,
    apartmentName: raw?.apartment_name || raw?.apartmentName || undefined,
    totalFlatsAvailable: Number(raw?.total_flats_available || raw?.totalFlatsAvailable || 0) || undefined,
    sourcePlatform: raw?.source_platform || raw?.sourcePlatform || undefined,
    sourceUrl: raw?.source_url || raw?.sourceUrl || undefined,
    address: raw?.address || raw?.title || "Address unavailable",
    locality,
    city: raw?.city || "Unknown city",
    price: Number(raw?.price || 0),
    priceType: "rent",
    size: Number(raw?.size || raw?.size_sqft || 0),
    bhk,
    floor: raw?.floor || "Floor not provided",
    bathrooms: Number(raw?.bathrooms || 0) || undefined,
    balconies: Number(raw?.balconies || 0) || undefined,
    furnishing: raw?.furnishing || raw?.furnished_status || "Not specified",
    amenities: Array.isArray(raw?.amenities) ? raw.amenities : [],
    matchScore: Number(raw?.matchScore || raw?.match_score || Math.max(60, 88 - rawFlags.length * 8)),
    legalStatus,
    photoRedFlags: rawFlags,
    aiInsight: raw?.ai_card_summary || raw?.aiCardSummary || raw?.aiInsight || `${bhk} listing in ${locality}.`,
    daysListed: Number(raw?.daysListed || raw?.listed_days_ago || 0),
    images,
  };
}

export function SimilarProperties({ propertyId }: { propertyId: string }) {
  const [similarProps, setSimilarProps] = useState<Property[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function fetchSimilar() {
      try {
        const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:10000";
        const res = await fetch(`${apiUrl}/api/properties/${propertyId}/similar?limit=3`);
        const json = await res.json();
        if (Array.isArray(json.data)) {
          setSimilarProps(json.data.map(normalizeSimilarProperty));
        }
      } catch (err) {
        console.error("Failed to fetch similar properties", err);
      } finally {
        setLoading(false);
      }
    }
    fetchSimilar();
  }, [propertyId]);

  if (!loading && similarProps.length === 0) {
    return null;
  }

  return (
    <div className="mt-12 mb-8">
      <h3 className="font-playfair text-2xl text-charcoal mb-6 border-b border-border-custom pb-2">
        Similar Properties You May Like
      </h3>
      
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
        {loading ? (
          Array.from({ length: 3 }).map((_, i) => (
            <SkeletonCard key={`sim-skeleton-${i}`} className="w-full" />
          ))
        ) : (
          similarProps.map((prop, i) => (
            <div key={prop.id || i} className="w-full min-w-0">
              <PropertyCard
                property={prop}
                className="max-w-none w-full"
                isSavedToPipeline={false}
                isSavedToAlerts={false}
              />
            </div>
          ))
        )}
      </div>
    </div>
  );
}
