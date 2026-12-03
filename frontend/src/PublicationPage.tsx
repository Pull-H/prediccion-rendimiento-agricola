import { useQuery } from '@tanstack/react-query'
import { ArrowDownToLine, FileText, Image as ImageIcon } from 'lucide-react'
import { API_BASE, request } from './api'
import { usePreferences } from './preferences'

type Figure = { id: number; title: string; caption: string; interpretation: string; limitations: string
  png: string; tiff?: string | null; pdf?: string | null; preview: string; dpi?: number | null; width_px: number; height_px: number }
type ResearchTable = { id: number; title: string; headers: string[]; rows: string[][]; note: string }
type Catalogue = { title: string; affiliation: string; scientific_status: string; generated_at_utc: string
  dataset_sha256: string; software_doi?: string; manuscript?: { docx?: string; pdf?: string }
  figures: Figure[]; tables: ResearchTable[]; files: Record<string, { sha256: string; bytes: number }> }

const url = (filename: string, download = false) => `${API_BASE}/publication/files/${encodeURIComponent(filename)}${download ? '?download=true' : ''}`

export default function PublicationPage() {
  const { t } = usePreferences()
  const query = useQuery({ queryKey: ['publication'], queryFn: () => request<Catalogue>('/publication'), retry: false })
  const catalogue = query.data
  return <>
    <div className="page-header"><div><span className="eyebrow">{t('COMUNICACIÓN CIENTÍFICA', 'SCIENTIFIC COMMUNICATION')}</span><h1>{t('Artículo y figuras', 'Article and figures')}</h1><p>{t('Manuscrito, figuras y tablas del artículo de AgroVisión con el caso retrospectivo de trigo.', 'Manuscript, figures and tables of the AgroVisión article and its retrospective wheat case study.')}</p></div></div>
    {query.isLoading && <p role="status">{t('Cargando materiales científicos…', 'Loading scientific materials…')}</p>}
    {query.error && <p className="error-box" role="alert">{query.error.message}</p>}
    {catalogue && <>
      <section className="panel statistics-section"><h2><FileText size={19} />{t('Manuscrito', 'Manuscript')}</h2>
        <p lang="es"><strong>{catalogue.title}</strong></p>
        <p>{catalogue.affiliation}. <span lang="es">{catalogue.scientific_status}.</span>{catalogue.software_doi && <> {t('Software', 'Software')}: <a className="text-link" href={`https://doi.org/${catalogue.software_doi}`} target="_blank" rel="noreferrer">doi:{catalogue.software_doi}</a></>}</p>
        {catalogue.manuscript?.pdf || catalogue.manuscript?.docx ? <div className="publication-downloads">
          {catalogue.manuscript?.pdf && <a className="button button-outline" href={url(catalogue.manuscript.pdf, true)} download><ArrowDownToLine size={15} />PDF</a>}
          {catalogue.manuscript?.docx && <a className="button button-outline" href={url(catalogue.manuscript.docx, true)} download><ArrowDownToLine size={15} />Word</a>}
        </div> : <p className="declared-note">{t('El manuscrito completo se publicará tras su aceptación editorial; aquí se muestran sus figuras y tablas.', 'The full manuscript will be released after editorial acceptance; its figures and tables are shown here.')}</p>}
      </section>
      <section className="panel statistics-section"><h2><ImageIcon size={19} />{t('Figuras científicas', 'Scientific figures')}</h2>
        <p>{t('Vista previa ligera; descarga los originales en PNG o TIFF. Cada figura incluye una explicación y los límites de su interpretación.', 'Lightweight previews; download the PNG or TIFF originals. Each figure includes an explanation and interpretation limits.')}</p>
        <nav className="publication-index" aria-label={t('Índice de figuras', 'Figure index')}>{catalogue.figures.map(figure => <a key={figure.id} href={`#figura-${figure.id}`}>{t('Figura', 'Figure')} {figure.id}</a>)}</nav>
      </section>
      {catalogue.figures.map(figure => <section className="panel statistics-section publication-figure" id={`figura-${figure.id}`} key={figure.id}>
        <h2>{t('Figura', 'Figure')} {figure.id}. <span lang="es">{figure.title}</span></h2>
        <figure><a href={url(figure.png)} target="_blank" rel="noreferrer" aria-label={t(`Abrir figura ${figure.id} en tamaño original`, `Open figure ${figure.id} at full size`)}>
          <img src={url(figure.preview)} loading="lazy" alt={figure.title} lang="es" width={Math.round(figure.width_px/4)} height={Math.round(figure.height_px/4)} />
        </a><figcaption lang="es">{figure.caption}</figcaption></figure>
        <div className="publication-explanation"><h3>{t('Cómo interpretar la figura', 'How to interpret the figure')}</h3><p lang="es">{figure.interpretation}</p><h3>{t('Qué no permite concluir', 'What the figure cannot establish')}</h3><p lang="es">{figure.limitations}</p></div>
        <div className="publication-downloads">
          <a className="button button-outline" href={url(figure.png,true)} download><ArrowDownToLine size={15} /> PNG{figure.dpi ? ` · ${figure.dpi} dpi` : ''}</a>
          {figure.tiff && <a className="button button-outline" href={url(figure.tiff,true)} download><ArrowDownToLine size={15} /> TIFF</a>}
          {figure.pdf && <a className="button button-outline" href={url(figure.pdf,true)} download><ArrowDownToLine size={15} />PDF</a>}
        </div><p className="declared-note">Original: {figure.width_px} × {figure.height_px} {t('píxeles', 'pixels')}{figure.dpi ? ` · ${figure.dpi} dpi` : ''}. {t('Las explicaciones son descriptivas y no establecen causalidad.', 'Explanations are descriptive and do not establish causation.')}</p>
      </section>)}
      <section className="panel statistics-section"><h2><FileText size={19} />{t('Tablas del artículo', 'Article tables')}</h2><p>{t('Las tablas incluidas en el manuscrito, con notas y unidades.', 'The tables included in the manuscript, with notes and units.')}</p></section>
      {catalogue.tables.map(table => <section className="panel statistics-section" key={table.id}>
        <h2>{t('Tabla', 'Table')} {table.id}. <span lang="es">{table.title}</span></h2>
        <div className="table-scroll"><table lang="es"><thead><tr>{table.headers.map((header, index) => <th key={index}>{header}</th>)}</tr></thead><tbody>
          {table.rows.map((row,index) => <tr key={index}>{row.map((cell,column) => <td key={column}>{cell}</td>)}</tr>)}
        </tbody></table></div><p className="declared-note" lang="es">{table.note}</p>
        <a className="text-link" href={url(`tabla_${String(table.id).padStart(2,'0')}.csv`,true)} download>{t('Descargar CSV', 'Download CSV')}</a>
      </section>)}
    </>}
  </>
}
