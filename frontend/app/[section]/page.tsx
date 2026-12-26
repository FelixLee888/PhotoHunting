import { PhotosLibrary } from "../../components/PhotosLibrary";
import "../photos.css";

const sections = ["people", "favourites", "memories", "albums", "videos", "trash"] as const;
export const dynamicParams = false;

export function generateStaticParams() {
  return sections.map(section => ({ section }));
}

export default async function LibrarySectionPage({ params }: {
  params: Promise<{ section: typeof sections[number] }>;
}) {
  const { section } = await params;
  return <PhotosLibrary key={section} initialSection={section === "videos" ? "photos" : section}
    initialMediaType={section === "videos" ? "video" : ""} />;
}
