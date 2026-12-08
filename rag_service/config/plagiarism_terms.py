"""
Domain terms the similarity checker's exact layer ignores (core/corpus_index.py).

Model names, datasets, metrics and standard abbreviations are shared by every
paper in a field, so a run of them ("BERT ... GLUE ... F1 ... SQuAD") says
nothing about copying. Tokens listed here are dropped before 6-grams are
built, on both the corpus side and the query side.

Write each term in lowercase, one word per entry (multi-word names are split
into words when matching, so add their distinctive words, e.g. "imagenet").
Editing this list changes the index: the next `python core/plagiarism.py
build-index` notices and rebuilds.
"""

DOMAIN_TERMS = frozenset('''
bert roberta albert distilbert electra xlnet gpt gpt2 gpt3 gpt4 t5 bart llama elmo
word2vec glove fasttext doc2vec skipgram cbow
lstm bilstm gru rnn rnns cnn cnns crf crfs hmm hmms svm svms lda plsa lsa mlp transformer transformers
resnet vgg alexnet inception lenet unet yolo gan gans vae vaes
imagenet cifar mnist coco squad glue superglue snli multinli mnli sst wmt conll ptb wikitext
bleu rouge meteor cider perplexity f1 auc roc precision recall accuracy mse rmse mae map ndcg
sgd adam adagrad rmsprop relu softmax sigmoid tanh dropout
nlp ner pos qa mt asr ocr nli
tf idf tfidf bow
'''.split())
