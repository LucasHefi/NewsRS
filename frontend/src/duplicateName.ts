/** Stay within the server's code-point limit without splitting a grapheme when supported. */
export function duplicateName(name:string):string {
  const maxPrefix=152
  const Segmenter=(Intl as unknown as {Segmenter?:new(locale?:string|string[],options?:{granularity:'grapheme'})=>{segment(input:string):Iterable<{segment:string}>}}).Segmenter
  const segments=Segmenter ? Array.from(new Segmenter(undefined,{granularity:'grapheme'}).segment(name),item=>item.segment) : Array.from(name)
  let prefix='',used=0
  for(const segment of segments) {
    const size=Array.from(segment).length
    if(used+size>maxPrefix) break
    prefix+=segment;used+=size
  }
  return prefix ? `${prefix} — kopie` : 'Kopie'
}
