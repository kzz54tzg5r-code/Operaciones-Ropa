"""PDF directo de libros generados por la demo, sin procesos externos.
No reemplaza el conversor privado ni acepta archivos cargados por usuarios."""
from io import BytesIO
from math import ceil
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor

def color(obj,default):
    if obj is not None and obj.type=="rgb" and isinstance(obj.rgb,str) and len(obj.rgb)>=6:
        return HexColor("#"+obj.rgb[-6:])
    return HexColor(default)

def text(c):
    v=c.value
    if v is None:return ""
    if isinstance(v,(int,float)) and not isinstance(v,bool):
        f=c.number_format
        if "%" in f:return f"{v:.1%}"
        if "$" in f:return f"${v:,.0f}"
        return f"{v:,.1f}" if "0.0" in f else f"{v:,.0f}"
    return str(v)

def renderizar_demo(data,names):
    if len(data)>20*1024*1024:raise ValueError("Libro de demostración demasiado grande")
    wb=load_workbook(BytesIO(data),data_only=True,keep_links=False)
    buf=BytesIO();pdf=canvas.Canvas(buf,pageCompression=1)
    pdf.setTitle("Price Shoes · Reportes comerciales DEMOSTRACIÓN")
    try:
        for name in names:
            ws=wb[name];n=ws.max_column;rows=ws.max_row
            if n>40 or rows>10000:raise ValueError("Vista fuera de límites de PDF; dividir detalle")
            W=1190 if n>12 else 842;H=842 if n>12 else 595
            margin=22;usable=W-2*margin
            widths=[max(7,min(58,ws.column_dimensions[get_column_letter(j)].width or 13)) for j in range(1,n+1)]
            # Proporción de columnas; la página utiliza A3 o A4 horizontal.
            widths=[x/sum(widths)*usable for x in widths]
            xs=[margin]
            for x in widths:xs.append(xs[-1]+x)
            merges={}
            covered=set()
            for rg in ws.merged_cells.ranges:
                merges[(rg.min_row,rg.min_col)]=(rg.max_row,rg.max_col)
                for r in range(rg.min_row,rg.max_row+1):
                    for j in range(rg.min_col,rg.max_col+1):
                        if (r,j)!=(rg.min_row,rg.min_col):covered.add((r,j))
            title=ws.print_title_rows
            if title:
                try:fixed=min(rows,int(title.split(":")[-1].replace("$","")))
                except ValueError:fixed=min(rows,2)
            else:fixed=min(rows,2)
            fixed=max([fixed]+[r2 for (r1,c1),(r2,c2) in merges.items() if r1<=fixed])
            def rh(r):return min(64,max(16,float(ws.row_dimensions[r].height or 17)))
            page_no=0;cursor=fixed+1
            while cursor<=rows or page_no==0:
                page_no+=1;pdf.setPageSize((W,H))
                pdf.setFillColor(HexColor("#19365C"));pdf.rect(margin,H-37,usable,19,fill=1,stroke=0)
                pdf.setFillColor(HexColor("#FFFFFF"));pdf.setFont("Helvetica-Bold",9)
                pdf.drawString(margin+5,H-30,"PRICE SHOES · DEMOSTRACIÓN · "+name[:65])
                pdf.drawRightString(W-margin-5,H-30,f"Pág. {page_no}")
                selected=list(range(1,fixed+1));remaining=H-78-sum(rh(r) for r in selected)
                while cursor<=rows and remaining>=rh(cursor):
                    selected.append(cursor);remaining-=rh(cursor);cursor+=1
                if cursor<=rows and len(selected)==fixed:raise ValueError("Encabezado excede la página")
                top=H-43;ys={}
                for r in selected:ys[r]=top;top-=rh(r)
                for r in selected:
                    for j in range(1,n+1):
                        if (r,j) in covered:continue
                        c=ws.cell(r,j);r2,j2=merges.get((r,j),(r,j))
                        rr=[q for q in selected if r<=q<=r2]
                        hh=sum(rh(q) for q in rr);ww=xs[j2]-xs[j-1];x=xs[j-1];y=ys[r]-hh
                        fill=color(c.fill.fgColor,"#FFFFFF") if c.fill.patternType=="solid" else HexColor("#F5F7FA" if r%2==0 else "#FFFFFF")
                        pdf.setFillColor(fill);pdf.setStrokeColor(HexColor("#B9C8D8"));pdf.setLineWidth(.35)
                        pdf.rect(x,y,ww,hh,fill=1,stroke=1)
                        txt=text(c)
                        if not txt:continue
                        font="Helvetica-Bold" if c.font.bold else "Helvetica"
                        size=min(10,float(c.font.sz or 9),hh-4)
                        pdf.setFillColor(color(c.font.color,"#19365C"))
                        # Ajuste de texto sin eliminar cifras. Dividir palabras largas si es necesario.
                        lines=[]
                        if len(txt)>0 and pdf.stringWidth(txt,font,size)>ww-6 and (c.alignment.wrap_text or j2>j):
                            line=""
                            for word in txt.split():
                                test=(line+" "+word).strip()
                                if line and pdf.stringWidth(test,font,size)>ww-6:lines.append(line);line=word
                                else:line=test
                            if line:lines.append(line)
                        else:lines=[txt]
                        if not lines:continue
                        maxw=max(pdf.stringWidth(s,font,size) for s in lines)
                        size=min(size,size*(ww-6)/maxw if maxw else size,(hh-4)/len(lines))
                        if size<3.5: # Mantener todos los valores, incluso en una matriz muy ancha.
                            size=max(1.5,size)
                        pdf.setFont(font,size)
                        yy=y+(hh+len(lines)*size)/2-size
                        for line in lines:
                            if c.alignment.horizontal=="center" or r<=2 or j2>j:
                                pdf.drawCentredString(x+ww/2,yy,line)
                            elif isinstance(c.value,(int,float)):pdf.drawRightString(x+ww-3,yy,line)
                            else:pdf.drawString(x+3,yy,line)
                            yy-=size
                pdf.setFont("Helvetica",8);pdf.setFillColor(HexColor("#566476"))
                pdf.drawString(margin,16,"CIFRAS FICTICIAS · UNIVERSO DE MUESTRA · NO ES CIERRE OFICIAL")
                pdf.showPage()
        pdf.save()
        return buf.getvalue()
    finally:wb.close()
